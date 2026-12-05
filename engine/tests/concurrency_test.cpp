// Concurrency tests for Exchange. They are meaningful mainly when built with
// -DTRADECORE_SANITIZE=thread (CI does this): ThreadSanitizer then reports any
// data race. Without TSan they still check conservation invariants.
#include <gtest/gtest.h>

#include <algorithm>
#include <atomic>
#include <map>
#include <mutex>
#include <random>
#include <thread>
#include <vector>

#include "test_helpers.hpp"
#include "tradecore/exchange.hpp"

using namespace tradecore;
using namespace tc_test;

namespace {
struct Totals {
  std::mutex mu;
  std::map<OrderId, Qty> submitted;  // id -> qty
  std::map<OrderId, Qty> filled;
  std::map<OrderId, Qty> cancelled;
  std::vector<TradeId> trade_ids;
};
}  // namespace

TEST(ConcurrencyTest, ParallelSubmitAndCancelConservesQuantity) {
  Exchange ex;
  const std::vector<std::string> syms{"A", "B", "C", "D"};
  for (auto& s : syms) ex.add_symbol(s);

  constexpr int kThreads = 8;
  constexpr int kOrdersPerThread = 5000;
  std::atomic<OrderId> next_id{1};
  Totals totals;
  std::map<OrderId, std::string> sym_of;
  std::mutex sym_mu;

  auto worker = [&](int t) {
    std::mt19937 rng(static_cast<unsigned>(t * 7919 + 1));
    std::vector<std::pair<std::string, OrderId>> mine;
    for (int i = 0; i < kOrdersPerThread; ++i) {
      const auto& sym = syms[static_cast<std::size_t>(rng() % syms.size())];
      if (!mine.empty() && rng() % 5 == 0) {
        auto [s, id] = mine[rng() % mine.size()];
        auto c = ex.cancel(s, id);
        if (c.ok) {
          std::lock_guard g(totals.mu);
          totals.cancelled[id] += c.cancelled_qty;
        }
        continue;
      }
      OrderId id = next_id.fetch_add(1);
      Side side = rng() % 2 ? Side::Buy : Side::Sell;
      Price px = 1000 + static_cast<Price>(rng() % 21) - 10;
      Qty q = 1 + static_cast<Qty>(rng() % 50);
      // Each order gets a unique user so self-trade prevention never fires.
      auto r = ex.submit(sym, limit(id, id, side, px, q));
      {
        std::lock_guard g(sym_mu);
        sym_of[id] = sym;
      }
      std::lock_guard g(totals.mu);
      totals.submitted[id] = q;
      for (auto& tr : r.trades) {
        totals.filled[tr.buy_order_id] += tr.qty;
        totals.filled[tr.sell_order_id] += tr.qty;
        totals.trade_ids.push_back(tr.id);
      }
      if (r.remaining_qty > 0) mine.emplace_back(sym, id);
    }
  };

  std::vector<std::thread> threads;
  for (int t = 0; t < kThreads; ++t) threads.emplace_back(worker, t);
  for (auto& th : threads) th.join();

  // 1. Each book is internally consistent and not crossed.
  for (auto& s : syms) EXPECT_TRUE(ex.check_invariants(s)) << s;

  // 2. Every trade id is unique.
  auto ids = totals.trade_ids;
  std::sort(ids.begin(), ids.end());
  EXPECT_EQ(std::adjacent_find(ids.begin(), ids.end()), ids.end());

  // 3. Conservation: submitted = filled + cancelled + still resting, per order.
  std::map<OrderId, Qty> resting;
  for (auto& s : syms)
    for (auto& o : ex.orders(s)) resting[o.id] = o.remaining_qty;
  for (auto& [id, q] : totals.submitted) {
    Qty f = totals.filled.count(id) ? totals.filled[id] : 0;
    Qty c = totals.cancelled.count(id) ? totals.cancelled[id] : 0;
    Qty r = resting.count(id) ? resting[id] : 0;
    ASSERT_EQ(q, f + c + r) << "order " << id;
  }
}

TEST(ConcurrencyTest, ConcurrentReadersDuringWrites) {
  Exchange ex;
  ex.add_symbol("A");
  std::atomic<bool> stop{false};
  std::thread reader([&] {
    while (!stop.load()) {
      auto s = ex.snapshot("A", 10);
      if (s.best_bid && s.best_ask) {
        ASSERT_LT(*s.best_bid, *s.best_ask);  // never observe a crossed book
      }
    }
  });
  std::mt19937 rng(3);
  for (OrderId id = 1; id <= 20000; ++id) {
    ex.submit("A", limit(id, id, rng() % 2 ? Side::Buy : Side::Sell, 990 + static_cast<Price>(rng() % 21), 1 + static_cast<Qty>(rng() % 9)));
  }
  stop = true;
  reader.join();
  EXPECT_TRUE(ex.check_invariants("A"));
}

TEST(ConcurrencyTest, AddSymbolWhileTrading) {
  Exchange ex;
  ex.add_symbol("A");
  std::thread adder([&] {
    for (int i = 0; i < 200; ++i) ex.add_symbol("S" + std::to_string(i));
  });
  for (OrderId id = 1; id <= 5000; ++id) ex.submit("A", limit(id, id, id % 2 ? Side::Buy : Side::Sell, 1000, 1));
  adder.join();
  EXPECT_EQ(ex.symbols().size(), 201u);
  EXPECT_TRUE(ex.check_invariants("A"));
}
