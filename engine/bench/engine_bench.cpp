// TradeCore matching engine benchmark harness.
//
// Usage: tradecore_bench [--out report.json] [--repeat N] [--quick]
//
// Every scenario pre-generates its operations from a fixed seed (so RNG cost
// is excluded and runs are reproducible), then:
//   * throughput pass: runs all operations back to back, wall-clock timed
//   * latency pass:    re-runs the same operations on a fresh book, timing
//                      every call with steady_clock (adds ~20-40 ns of timer
//                      overhead per operation, reported as-is)
// Each scenario runs once as an unmeasured warm-up, then --repeat times; the
// MEDIAN run (by throughput) is reported.
// Memory is the process resident set size (RSS) read from /proc/self/statm.
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <functional>
#include <memory>
#include <random>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#include <sys/resource.h>
#include <unistd.h>

#include "tradecore/exchange.hpp"
#include "tradecore/order_book.hpp"

using namespace tradecore;
using Clock = std::chrono::steady_clock;

namespace {

struct Op {
  enum Kind : std::uint8_t { Submit, Cancel } kind;
  OrderRequest req;
  OrderId cancel_id;
};

struct Result {
  std::string scenario;
  std::size_t ops{};
  double ops_per_sec{};
  double mean_ns{};
  double p50_ns{};
  double p95_ns{};
  double p99_ns{};
  double p999_ns{};
  double max_ns{};
  std::size_t trades{};
  std::size_t resting_after{};
  double rss_mb{};
  double peak_rss_mb{};
};

double rss_mb() {
  std::ifstream f("/proc/self/statm");
  long pages = 0, resident = 0;
  f >> pages >> resident;
  return static_cast<double>(resident) * static_cast<double>(sysconf(_SC_PAGESIZE)) / (1024.0 * 1024.0);
}

double peak_rss_mb() {
  rusage ru{};
  getrusage(RUSAGE_SELF, &ru);
  return static_cast<double>(ru.ru_maxrss) / 1024.0;  // Linux reports KiB
}

// Realistic mixed flow around a slowly drifting mid price:
//   ~65% limit orders within +-20 ticks of mid (about half cross the spread)
//   ~25% cancels of a random live order id
//   ~10% market orders
std::vector<Op> make_mixed(std::size_t n, std::uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::vector<Op> ops;
  ops.reserve(n);
  std::vector<OrderId> live;
  live.reserve(n);
  Price mid = 10'000;
  OrderId next = 1;
  for (std::size_t i = 0; i < n; ++i) {
    if (i % 1000 == 0) mid += static_cast<Price>(rng() % 11) - 5;
    const auto r = rng() % 100;
    Op op{};
    if (r < 25 && !live.empty()) {
      const std::size_t k = rng() % live.size();
      op.kind = Op::Cancel;
      op.cancel_id = live[k];
      live[k] = live.back();
      live.pop_back();
    } else {
      op.kind = Op::Submit;
      op.req.id = next++;
      op.req.user = 1 + rng() % 10'000;
      op.req.side = (rng() & 1) ? Side::Buy : Side::Sell;
      op.req.qty = 1 + static_cast<Qty>(rng() % 100);
      if (r < 35) {
        op.req.type = OrderType::Market;
        op.req.tif = TimeInForce::IOC;
        op.req.price = 0;
      } else {
        op.req.type = OrderType::Limit;
        const Price off = static_cast<Price>(rng() % 41) - 20;
        op.req.price = op.req.side == Side::Buy ? mid + off - 5 : mid + off + 5;
        live.push_back(op.req.id);
      }
    }
    ops.push_back(op);
  }
  return ops;
}

// Non-crossing adds into a deep book, then cancels of every order.
std::vector<Op> make_add_cancel(std::size_t n, std::uint64_t seed) {
  std::mt19937_64 rng(seed);
  std::vector<Op> ops;
  ops.reserve(n * 2);
  for (std::size_t i = 0; i < n; ++i) {
    Op op{};
    op.kind = Op::Submit;
    op.req.id = i + 1;
    op.req.user = 1 + rng() % 1000;
    op.req.side = (i & 1) ? Side::Buy : Side::Sell;
    op.req.type = OrderType::Limit;
    const Price lvl = static_cast<Price>(rng() % 1000);
    op.req.price = op.req.side == Side::Buy ? 10'000 - 1 - lvl : 10'000 + 1 + lvl;
    op.req.qty = 1 + static_cast<Qty>(rng() % 100);
    ops.push_back(op);
  }
  std::vector<OrderId> ids(n);
  for (std::size_t i = 0; i < n; ++i) ids[i] = i + 1;
  std::shuffle(ids.begin(), ids.end(), rng);
  for (auto id : ids) {
    Op op{};
    op.kind = Op::Cancel;
    op.cancel_id = id;
    ops.push_back(op);
  }
  return ops;
}

double percentile(std::vector<std::uint32_t>& v, double p) {
  if (v.empty()) return 0;
  const std::size_t k = std::min(v.size() - 1, static_cast<std::size_t>(p * static_cast<double>(v.size() - 1)));
  std::nth_element(v.begin(), v.begin() + static_cast<long>(k), v.end());
  return v[k];
}

Result run_single(const std::string& name, const std::vector<Op>& ops) {
  Result res;
  res.scenario = name;
  res.ops = ops.size();
  {
    auto book = std::make_unique<OrderBook>();
    std::size_t trades = 0;
    const auto t0 = Clock::now();
    for (const auto& op : ops) {
      if (op.kind == Op::Submit) {
        trades += book->submit(op.req).trades.size();
      } else {
        book->cancel(op.cancel_id);
      }
    }
    const double secs = std::chrono::duration<double>(Clock::now() - t0).count();
    res.ops_per_sec = static_cast<double>(ops.size()) / secs;
    res.trades = trades;
    res.resting_after = book->order_count();
    res.rss_mb = rss_mb();
  }
  {
    auto book = std::make_unique<OrderBook>();
    std::vector<std::uint32_t> lat;
    lat.reserve(ops.size());
    double sum = 0;
    for (const auto& op : ops) {
      const auto t0 = Clock::now();
      if (op.kind == Op::Submit) {
        auto r = book->submit(op.req);
        (void)r;
      } else {
        book->cancel(op.cancel_id);
      }
      const auto ns = std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - t0).count();
      lat.push_back(static_cast<std::uint32_t>(std::min<long long>(ns, UINT32_MAX)));
      sum += static_cast<double>(ns);
    }
    res.mean_ns = sum / static_cast<double>(lat.size());
    res.max_ns = *std::max_element(lat.begin(), lat.end());
    res.p50_ns = percentile(lat, 0.50);
    res.p95_ns = percentile(lat, 0.95);
    res.p99_ns = percentile(lat, 0.99);
    res.p999_ns = percentile(lat, 0.999);
  }
  res.peak_rss_mb = peak_rss_mb();
  return res;
}

// T threads, each driving its own symbol through the locked Exchange API
// (shared=false), or all T threads hammering ONE symbol (shared=true).
Result run_threads(int threads, bool shared, std::size_t per_thread) {
  Result res;
  res.scenario = std::string(shared ? "exchange_contended_1sym_" : "exchange_parallel_") + std::to_string(threads) + "t";
  std::vector<std::vector<Op>> ops(static_cast<std::size_t>(threads));
  for (int t = 0; t < threads; ++t) {
    ops[static_cast<std::size_t>(t)] = make_mixed(per_thread, 1000 + static_cast<std::uint64_t>(t));
    // Give each thread a disjoint id space so shared-book ids never collide.
    for (auto& op : ops[static_cast<std::size_t>(t)]) {
      const OrderId base = static_cast<OrderId>(t) * 100'000'000ULL;
      if (op.kind == Op::Submit) op.req.id += base; else op.cancel_id += base;
    }
  }
  Exchange ex;
  for (int t = 0; t < threads; ++t) ex.add_symbol("S" + std::to_string(t));
  std::atomic<std::size_t> trades{0};
  const auto t0 = Clock::now();
  std::vector<std::thread> pool;
  for (int t = 0; t < threads; ++t) {
    pool.emplace_back([&, t] {
      const std::string sym = shared ? "S0" : "S" + std::to_string(t);
      std::size_t local = 0;
      for (const auto& op : ops[static_cast<std::size_t>(t)]) {
        if (op.kind == Op::Submit) local += ex.submit(sym, op.req).trades.size();
        else ex.cancel(sym, op.cancel_id);
      }
      trades += local;
    });
  }
  for (auto& th : pool) th.join();
  const double secs = std::chrono::duration<double>(Clock::now() - t0).count();
  res.ops = per_thread * static_cast<std::size_t>(threads);
  res.ops_per_sec = static_cast<double>(res.ops) / secs;
  res.trades = trades.load();
  res.rss_mb = rss_mb();
  res.peak_rss_mb = peak_rss_mb();
  return res;
}

template <typename F>
Result median_of(int repeat, F&& f) {
  (void)f();  // warm-up run (page faults, allocator growth, caches); discarded
  std::vector<Result> rs;
  for (int i = 0; i < repeat; ++i) rs.push_back(f());
  std::sort(rs.begin(), rs.end(), [](const Result& a, const Result& b) { return a.ops_per_sec < b.ops_per_sec; });
  return rs[rs.size() / 2];
}

std::string cpu_model() {
  std::ifstream f("/proc/cpuinfo");
  std::string line;
  while (std::getline(f, line)) {
    if (line.rfind("model name", 0) == 0) return line.substr(line.find(':') + 2);
  }
  return "unknown";
}

std::string json_escape(const std::string& s) {
  std::string o;
  for (char c : s) {
    if (c == '"' || c == '\\') o += '\\';
    o += c;
  }
  return o;
}

}  // namespace

int main(int argc, char** argv) {
  std::string out;
  int repeat = 5;
  bool quick = false;
  for (int i = 1; i < argc; ++i) {
    if (!std::strcmp(argv[i], "--out") && i + 1 < argc) out = argv[++i];
    else if (!std::strcmp(argv[i], "--repeat") && i + 1 < argc) repeat = std::max(1, std::atoi(argv[++i]));
    else if (!std::strcmp(argv[i], "--quick")) quick = true;
  }
  if (quick) repeat = 1;

  std::vector<Result> results;
  std::vector<std::size_t> sizes = quick ? std::vector<std::size_t>{10'000, 100'000}
                                         : std::vector<std::size_t>{10'000, 100'000, 1'000'000};
  for (auto n : sizes) {
    auto ops = make_mixed(n, 42);
    results.push_back(median_of(repeat, [&] { return run_single("mixed_flow_" + std::to_string(n), ops); }));
    std::fprintf(stderr, "done mixed %zu\n", n);
  }
  for (auto n : sizes) {
    auto ops = make_add_cancel(n, 7);
    results.push_back(median_of(repeat, [&] { return run_single("add_then_cancel_" + std::to_string(n), ops); }));
    std::fprintf(stderr, "done add/cancel %zu\n", n);
  }
  const std::size_t per_thread = quick ? 50'000 : 250'000;
  const unsigned hw = std::max(1u, std::thread::hardware_concurrency());
  for (int t : {1, 2, 4}) {
    if (static_cast<unsigned>(t) > hw) break;
    results.push_back(median_of(repeat, [&] { return run_threads(t, false, per_thread); }));
  }
  if (hw >= 4) results.push_back(median_of(repeat, [&] { return run_threads(4, true, per_thread); }));

  std::ostringstream js;
  js << "{\n  \"cpu\": \"" << json_escape(cpu_model()) << "\",\n  \"hardware_threads\": " << hw
     << ",\n  \"compiler\": \"" << json_escape(__VERSION__) << "\",\n  \"repeat\": " << repeat
     << ",\n  \"results\": [\n";
  for (std::size_t i = 0; i < results.size(); ++i) {
    const auto& r = results[i];
    js << "    {\"scenario\": \"" << r.scenario << "\", \"ops\": " << r.ops << ", \"ops_per_sec\": "
       << static_cast<long long>(r.ops_per_sec) << ", \"mean_ns\": " << static_cast<long long>(r.mean_ns)
       << ", \"p50_ns\": " << r.p50_ns << ", \"p95_ns\": " << r.p95_ns << ", \"p99_ns\": " << r.p99_ns
       << ", \"p999_ns\": " << r.p999_ns << ", \"max_ns\": " << r.max_ns << ", \"trades\": " << r.trades
       << ", \"resting_after\": " << r.resting_after << ", \"rss_mb\": " << r.rss_mb
       << ", \"peak_rss_mb\": " << r.peak_rss_mb << "}" << (i + 1 < results.size() ? "," : "") << "\n";
  }
  js << "  ]\n}\n";
  if (!out.empty()) {
    std::ofstream(out) << js.str();
  }

  std::printf("CPU: %s (%u hw threads), compiler: %s, median of %d runs\n\n", cpu_model().c_str(), hw, __VERSION__, repeat);
  std::printf("| scenario | ops | ops/sec | mean ns | p50 ns | p95 ns | p99 ns | p99.9 ns | trades | RSS MB |\n");
  std::printf("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n");
  for (const auto& r : results) {
    if (r.mean_ns > 0) {
      std::printf("| %s | %zu | %.0f | %.0f | %.0f | %.0f | %.0f | %.0f | %zu | %.1f |\n", r.scenario.c_str(), r.ops,
                  r.ops_per_sec, r.mean_ns, r.p50_ns, r.p95_ns, r.p99_ns, r.p999_ns, r.trades, r.rss_mb);
    } else {
      std::printf("| %s | %zu | %.0f | - | - | - | - | - | %zu | %.1f |\n", r.scenario.c_str(), r.ops, r.ops_per_sec,
                  r.trades, r.rss_mb);
    }
  }
  return 0;
}
