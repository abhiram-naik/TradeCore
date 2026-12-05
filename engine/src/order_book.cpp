#include "tradecore/order_book.hpp"

#include <algorithm>
#include <cassert>

namespace tradecore {

// ---------------------------------------------------------------- PriceLevel

void PriceLevel::push_back(OrderNode* n) noexcept {
  n->level = this;
  n->prev = tail;
  n->next = nullptr;
  if (tail != nullptr) {
    tail->next = n;
  } else {
    head = n;
  }
  tail = n;
  total_qty += n->remaining_qty;
  ++count;
}

void PriceLevel::unlink(OrderNode* n) noexcept {
  if (n->prev != nullptr) {
    n->prev->next = n->next;
  } else {
    head = n->next;
  }
  if (n->next != nullptr) {
    n->next->prev = n->prev;
  } else {
    tail = n->prev;
  }
  total_qty -= n->remaining_qty;
  --count;
  n->prev = n->next = nullptr;
  n->level = nullptr;
}

// ---------------------------------------------------------------- OrderBook

OrderBook::OrderBook(TradeIdSource* ids) : ids_(ids) {}

OrderBook::~OrderBook() {
  for (auto& [id, node] : index_) pool_.destroy(node);
}

TradeId OrderBook::next_trade_id() {
  if (ids_ == nullptr) return next_id_++;  // standalone book: simple counter
  if (next_id_ == id_end_) {
    next_id_ = ids_->reserve_trade_ids(TradeIdSource::kTradeIdBlock);
    id_end_ = next_id_ + TradeIdSource::kTradeIdBlock;
  }
  return next_id_++;
}

RejectReason OrderBook::validate(const OrderRequest& req) noexcept {
  if (req.qty <= 0 || req.qty > kMaxQty) return RejectReason::InvalidQuantity;
  if (req.type == OrderType::Limit) {
    if (req.price <= 0 || req.price > kMaxPrice) return RejectReason::InvalidPrice;
  } else {
    // Market order: price is an optional protection bound, 0 = none.
    if (req.price < 0 || req.price > kMaxPrice) return RejectReason::InvalidPrice;
  }
  return RejectReason::None;
}

ExecutionReport OrderBook::submit(const OrderRequest& req) {
  ExecutionReport rep;
  rep.order_id = req.id;

  if (auto r = validate(req); r != RejectReason::None) {
    rep.status = OrderStatus::Rejected;
    rep.reject_reason = r;
    return rep;
  }
  if (index_.contains(req.id)) {
    rep.status = OrderStatus::Rejected;
    rep.reject_reason = RejectReason::DuplicateOrderId;
    return rep;
  }

  ++seq_;
  Qty remaining = req.qty;
  const bool bounded = req.type == OrderType::Limit || req.price > 0;

  if (req.side == Side::Buy) {
    // A buy crosses every ask priced at or below its limit.
    match(req, remaining, rep, asks_,
          [&](Price ask) { return !bounded || ask <= req.price; });
  } else {
    // A sell crosses every bid priced at or above its limit.
    match(req, remaining, rep, bids_,
          [&](Price bid) { return !bounded || bid >= req.price; });
  }

  rep.filled_qty = req.qty - remaining;

  if (remaining == 0) {
    rep.status = OrderStatus::Filled;
  } else if (req.type == OrderType::Limit && req.tif == TimeInForce::GTC) {
    rest(req, req.qty, remaining);
    rep.remaining_qty = remaining;
    rep.status = rep.filled_qty > 0 ? OrderStatus::PartiallyFilled : OrderStatus::New;
  } else {
    // Market orders and IOC limits never rest: cancel what is left.
    rep.cancelled_qty = remaining;
    rep.status = OrderStatus::Cancelled;
    if (rep.filled_qty == 0 && req.type == OrderType::Market) {
      rep.reject_reason = RejectReason::NoLiquidity;
    }
  }
  return rep;
}

template <typename OppositeMap, typename Crosses>
void OrderBook::match(const OrderRequest& req, Qty& remaining, ExecutionReport& rep,
                      OppositeMap& book, Crosses crosses) {
  auto level_it = book.begin();
  while (remaining > 0 && level_it != book.end() && crosses(level_it->first)) {
    PriceLevel& level = level_it->second;
    OrderNode* node = level.head;
    while (remaining > 0 && node != nullptr) {
      OrderNode* next = node->next;  // node may be freed below

      if (node->user == req.user) {
        // Self-trade prevention, policy "cancel resting": the user's own
        // resting order is removed instead of trading with itself.
        rep.self_trade_cancelled.push_back(node->id);
        rep.self_trade_cancelled_qty.push_back(node->remaining_qty);
        level.unlink(node);
        index_.erase(node->id);
        pool_.destroy(node);
        node = next;
        continue;
      }

      const Qty q = std::min(remaining, node->remaining_qty);
      Trade t;
      t.id = next_trade_id();
      t.price = level.price;  // execution always at the resting order's price
      t.qty = q;
      t.aggressor = req.side;
      t.seq = seq_;
      if (req.side == Side::Buy) {
        t.buy_order_id = req.id;
        t.buyer = req.user;
        t.sell_order_id = node->id;
        t.seller = node->user;
      } else {
        t.buy_order_id = node->id;
        t.buyer = node->user;
        t.sell_order_id = req.id;
        t.seller = req.user;
      }
      rep.trades.push_back(t);

      remaining -= q;
      node->remaining_qty -= q;
      level.total_qty -= q;

      if (node->remaining_qty == 0) {
        level.unlink(node);
        index_.erase(node->id);
        pool_.destroy(node);
      }
      node = next;
    }
    if (level.empty()) {
      level_it = book.erase(level_it);
    } else {
      // Level still has quantity, so the incoming order must be done.
      break;
    }
  }
}

void OrderBook::rest(const OrderRequest& req, Qty original_qty, Qty remaining) {
  OrderNode* node = pool_.create();
  node->id = req.id;
  node->user = req.user;
  node->side = req.side;
  node->price = req.price;
  node->original_qty = original_qty;
  node->remaining_qty = remaining;
  node->seq = seq_;

  PriceLevel* level;
  if (req.side == Side::Buy) {
    auto [it, inserted] = bids_.try_emplace(req.price);
    level = &it->second;
  } else {
    auto [it, inserted] = asks_.try_emplace(req.price);
    level = &it->second;
  }
  level->price = req.price;
  level->push_back(node);
  index_.emplace(req.id, node);
}

void OrderBook::remove_node(OrderNode* n) {
  PriceLevel* level = n->level;
  const Price price = n->price;
  const Side side = n->side;
  level->unlink(n);
  index_.erase(n->id);
  pool_.destroy(n);
  if (level->empty()) {
    if (side == Side::Buy) {
      bids_.erase(price);
    } else {
      asks_.erase(price);
    }
  }
}

CancelResult OrderBook::cancel(OrderId id) {
  CancelResult res;
  res.order_id = id;
  auto it = index_.find(id);
  if (it == index_.end()) {
    res.reject_reason = RejectReason::UnknownOrder;
    return res;
  }
  OrderNode* n = it->second;
  res.ok = true;
  res.cancelled_qty = n->remaining_qty;
  res.filled_qty = n->original_qty - n->remaining_qty;
  remove_node(n);
  return res;
}

ExecutionReport OrderBook::restore(const OrderRequest& req, Qty original_qty) {
  ExecutionReport rep;
  rep.order_id = req.id;
  RejectReason r = validate(req);
  if (r == RejectReason::None && req.type != OrderType::Limit) r = RejectReason::InvalidPrice;
  if (r == RejectReason::None && original_qty < req.qty) r = RejectReason::InvalidQuantity;
  if (r == RejectReason::None && index_.contains(req.id)) r = RejectReason::DuplicateOrderId;
  if (r == RejectReason::None) {
    const bool crosses = req.side == Side::Buy ? (!asks_.empty() && req.price >= asks_.begin()->first)
                                               : (!bids_.empty() && req.price <= bids_.begin()->first);
    if (crosses) r = RejectReason::WouldCrossOnRestore;
  }
  if (r != RejectReason::None) {
    rep.status = OrderStatus::Rejected;
    rep.reject_reason = r;
    return rep;
  }
  ++seq_;
  rest(req, original_qty, req.qty);
  rep.remaining_qty = req.qty;
  rep.filled_qty = original_qty - req.qty;
  rep.status = rep.filled_qty > 0 ? OrderStatus::PartiallyFilled : OrderStatus::New;
  return rep;
}

std::optional<Price> OrderBook::best_bid() const noexcept {
  if (bids_.empty()) return std::nullopt;
  return bids_.begin()->first;
}

std::optional<Price> OrderBook::best_ask() const noexcept {
  if (asks_.empty()) return std::nullopt;
  return asks_.begin()->first;
}

std::optional<Price> OrderBook::spread() const noexcept {
  if (bids_.empty() || asks_.empty()) return std::nullopt;
  return asks_.begin()->first - bids_.begin()->first;
}

namespace {
template <typename Map>
std::vector<LevelView> depth_of(const Map& m, std::size_t levels) {
  std::vector<LevelView> out;
  out.reserve(std::min(levels, m.size()));
  for (const auto& [price, level] : m) {
    if (out.size() >= levels) break;
    out.push_back(LevelView{price, level.total_qty, level.count});
  }
  return out;
}

OrderView view_of(const OrderNode* n) {
  return OrderView{n->id, n->user, n->side, n->price, n->original_qty, n->remaining_qty, n->seq};
}

template <typename Map>
void collect(const Map& m, std::vector<OrderView>& out) {
  for (const auto& [price, level] : m) {
    for (const OrderNode* n = level.head; n != nullptr; n = n->next) out.push_back(view_of(n));
  }
}

template <typename Map>
bool levels_ok(const Map& m, const std::unordered_map<OrderId, OrderNode*>& index, std::size_t& seen) {
  for (const auto& [price, level] : m) {
    if (level.head == nullptr || level.price != price) return false;
    Qty total = 0;
    std::uint32_t count = 0;
    Sequence last_seq = 0;
    const OrderNode* prev = nullptr;
    for (const OrderNode* n = level.head; n != nullptr; n = n->next) {
      if (n->prev != prev || n->level != &level || n->price != price) return false;
      if (n->remaining_qty <= 0 || n->remaining_qty > n->original_qty) return false;
      if (n->seq < last_seq) return false;  // FIFO must be in time order
      auto it = index.find(n->id);
      if (it == index.end() || it->second != n) return false;
      last_seq = n->seq;
      total += n->remaining_qty;
      ++count;
      prev = n;
    }
    if (prev != level.tail || total != level.total_qty || count != level.count) return false;
    seen += count;
  }
  return true;
}
}  // namespace

std::vector<LevelView> OrderBook::bid_depth(std::size_t levels) const { return depth_of(bids_, levels); }
std::vector<LevelView> OrderBook::ask_depth(std::size_t levels) const { return depth_of(asks_, levels); }

std::optional<OrderView> OrderBook::find(OrderId id) const {
  auto it = index_.find(id);
  if (it == index_.end()) return std::nullopt;
  return view_of(it->second);
}

std::vector<OrderView> OrderBook::orders() const {
  std::vector<OrderView> out;
  out.reserve(index_.size());
  collect(bids_, out);
  collect(asks_, out);
  return out;
}

bool OrderBook::check_invariants() const {
  if (!bids_.empty() && !asks_.empty() && bids_.begin()->first >= asks_.begin()->first) return false;
  std::size_t seen = 0;
  if (!levels_ok(bids_, index_, seen) || !levels_ok(asks_, index_, seen)) return false;
  return seen == index_.size() && pool_.live() == index_.size();
}

}  // namespace tradecore
