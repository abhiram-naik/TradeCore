// Multi-instrument exchange facade.
//
// Concurrency model: every OrderBook is single threaded. Exchange owns one
// book per symbol and protects each book with its own std::mutex, so orders
// for DIFFERENT symbols can be matched in parallel while orders for the SAME
// symbol are strictly serialised (which is what price-time priority needs).
// The symbol table is copy-on-write: readers load an atomic pointer to an
// immutable map (no lock, no shared cache-line writes on the hot path);
// add_symbol() (rare) copies the map under a writer mutex and publishes the
// new one. Old tables are kept until the Exchange is destroyed so a reader
// can never see a freed table. An earlier version used std::shared_mutex for
// lookups; the benchmark showed its reader-count cache line bouncing between
// cores made 4 threads SLOWER than 1 (see docs/BENCHMARKS.md).
// Trade ids: books reserve blocks of ids from one atomic counter (see
// TradeIdSource). set_next_trade_id() must be called before trading starts
// (e.g. after recovery) to stay above ids already persisted.
#pragma once

#include <atomic>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <unordered_map>
#include <vector>

#include "tradecore/order_book.hpp"

namespace tradecore {

struct BookSnapshot {
  std::string symbol;
  std::optional<Price> best_bid;
  std::optional<Price> best_ask;
  std::vector<LevelView> bids;
  std::vector<LevelView> asks;
  std::size_t order_count{};
  Sequence sequence{};
};

class Exchange final : public TradeIdSource {
 public:
  Exchange();
  Exchange(const Exchange&) = delete;
  Exchange& operator=(const Exchange&) = delete;

  bool add_symbol(const std::string& symbol);
  [[nodiscard]] bool has_symbol(const std::string& symbol) const;
  [[nodiscard]] std::vector<std::string> symbols() const;

  ExecutionReport submit(const std::string& symbol, const OrderRequest& req);
  CancelResult cancel(const std::string& symbol, OrderId id);
  ExecutionReport restore(const std::string& symbol, const OrderRequest& req, Qty original_qty);
  // Drop every resting order of one symbol (used before rebuilding a book
  // from the database after a settlement failure).
  bool reset_symbol(const std::string& symbol);

  [[nodiscard]] BookSnapshot snapshot(const std::string& symbol, std::size_t levels) const;
  [[nodiscard]] std::optional<OrderView> find(const std::string& symbol, OrderId id) const;
  [[nodiscard]] std::vector<OrderView> orders(const std::string& symbol) const;
  [[nodiscard]] bool check_invariants(const std::string& symbol) const;

  void set_next_trade_id(TradeId next) noexcept { next_trade_id_.store(next); }
  [[nodiscard]] TradeId peek_next_trade_id() const noexcept { return next_trade_id_.load(); }
  TradeId reserve_trade_ids(TradeId n) override { return next_trade_id_.fetch_add(n); }

 private:
  struct Slot {
    explicit Slot(TradeIdSource* ids) : book(ids) {}
    mutable std::mutex mu;
    OrderBook book;
  };
  Slot* slot(const std::string& symbol) const;

  using Table = std::unordered_map<std::string, Slot*>;
  std::mutex writer_mu_;                          // serialises add_symbol
  std::vector<std::unique_ptr<Slot>> slots_;      // owns every book
  std::vector<std::unique_ptr<const Table>> tables_;  // every published table
  std::atomic<const Table*> table_{nullptr};
  std::atomic<TradeId> next_trade_id_{1};
};

}  // namespace tradecore
