// Limit order book for a single instrument with strict price-time priority.
//
// Data structures
//   bids_ : std::map<Price, PriceLevel, std::greater<>>   best (highest) first
//   asks_ : std::map<Price, PriceLevel, std::less<>>      best (lowest) first
//   Each PriceLevel holds an intrusive doubly linked FIFO list of OrderNodes
//   (earliest order at the head).
//   index_: std::unordered_map<OrderId, OrderNode*> for O(1) cancel lookup.
//   pool_ : ObjectPool<OrderNode> so nodes are not malloc'd per order.
//
// Complexity (P = number of distinct price levels on one side, F = fills)
//   add resting order   O(log P)   (amortised O(1) when the level exists and
//                                    is near the best price, via hint)
//   cancel              O(1) average + O(log P) only if the level empties
//   match               O(F + L log P), L = levels fully consumed
//   best bid / ask      O(1)
//   depth(k)            O(k)
//   memory              O(N + P), N = resting orders
//
// Thread safety: an OrderBook is NOT thread-safe. It is deliberately single
// threaded (deterministic, no locks on the hot path). Exchange serialises
// access per book with a mutex.
#pragma once

#include <cstddef>
#include <functional>
#include <map>
#include <optional>
#include <unordered_map>
#include <vector>

#include "tradecore/object_pool.hpp"
#include "tradecore/types.hpp"

namespace tradecore {

struct PriceLevel;

struct OrderNode {
  OrderId id{};
  UserId user{};
  Side side{};
  Price price{};
  Qty original_qty{};
  Qty remaining_qty{};
  Sequence seq{};
  OrderNode* prev{nullptr};
  OrderNode* next{nullptr};
  PriceLevel* level{nullptr};
};

struct PriceLevel {
  Price price{};
  Qty total_qty{};
  std::uint32_t count{};
  OrderNode* head{nullptr};
  OrderNode* tail{nullptr};

  void push_back(OrderNode* n) noexcept;
  void unlink(OrderNode* n) noexcept;
  [[nodiscard]] bool empty() const noexcept { return head == nullptr; }
};

// Hands out globally unique trade ids in BLOCKS. A book reserves a block of
// kTradeIdBlock ids with one atomic operation and then numbers its trades
// locally, so books on different threads do not fight over one atomic
// counter (the benchmark showed a per-trade fetch_add capped 4-thread
// throughput at the 1-thread level). Ids are unique and increasing within a
// book, but not globally ordered across books; gaps are expected.
class TradeIdSource {
 public:
  static constexpr TradeId kTradeIdBlock = 1024;
  virtual ~TradeIdSource() = default;
  // Returns the first id of a fresh block [first, first + n).
  virtual TradeId reserve_trade_ids(TradeId n) = 0;
};

class OrderBook {
 public:
  explicit OrderBook(TradeIdSource* ids = nullptr);
  ~OrderBook();
  OrderBook(const OrderBook&) = delete;
  OrderBook& operator=(const OrderBook&) = delete;

  // Validate, match against the opposite side, and rest any GTC limit
  // remainder. Never throws for business errors: they come back as Rejected.
  ExecutionReport submit(const OrderRequest& req);

  // Remove a resting order. O(1) average.
  CancelResult cancel(OrderId id);

  // Insert a previously accepted resting order WITHOUT matching (crash
  // recovery). Orders must be restored in their original priority order.
  // Rejects if the order would cross the opposite side.
  ExecutionReport restore(const OrderRequest& req, Qty original_qty);

  [[nodiscard]] std::optional<Price> best_bid() const noexcept;
  [[nodiscard]] std::optional<Price> best_ask() const noexcept;
  [[nodiscard]] std::optional<Price> spread() const noexcept;
  [[nodiscard]] std::vector<LevelView> bid_depth(std::size_t levels) const;
  [[nodiscard]] std::vector<LevelView> ask_depth(std::size_t levels) const;
  [[nodiscard]] std::optional<OrderView> find(OrderId id) const;
  [[nodiscard]] std::vector<OrderView> orders() const;  // all resting, priority order
  [[nodiscard]] std::size_t order_count() const noexcept { return index_.size(); }
  [[nodiscard]] std::size_t bid_levels() const noexcept { return bids_.size(); }
  [[nodiscard]] std::size_t ask_levels() const noexcept { return asks_.size(); }
  [[nodiscard]] Sequence sequence() const noexcept { return seq_; }

  // Debug invariant check used by tests: book not crossed, level totals
  // match their orders, index matches the lists. Returns false on violation.
  [[nodiscard]] bool check_invariants() const;

 private:
  using BidMap = std::map<Price, PriceLevel, std::greater<>>;
  using AskMap = std::map<Price, PriceLevel, std::less<>>;

  static RejectReason validate(const OrderRequest& req) noexcept;
  template <typename OppositeMap, typename Crosses>
  void match(const OrderRequest& req, Qty& remaining, ExecutionReport& rep,
             OppositeMap& book, Crosses crosses);
  void rest(const OrderRequest& req, Qty original_qty, Qty remaining);
  void remove_node(OrderNode* n);
  TradeId next_trade_id();

  BidMap bids_;
  AskMap asks_;
  std::unordered_map<OrderId, OrderNode*> index_;
  ObjectPool<OrderNode> pool_;
  TradeIdSource* ids_;
  TradeId next_id_{1};   // next id to hand out
  TradeId id_end_{1};    // end of the current block (exclusive)
  Sequence seq_{0};
};

}  // namespace tradecore
