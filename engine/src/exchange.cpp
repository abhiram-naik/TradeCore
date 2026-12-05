#include "tradecore/exchange.hpp"

#include <algorithm>

namespace tradecore {

Exchange::Exchange() {
  tables_.push_back(std::make_unique<const Table>());
  table_.store(tables_.back().get(), std::memory_order_release);
}

bool Exchange::add_symbol(const std::string& symbol) {
  std::lock_guard lock(writer_mu_);
  const Table* cur = table_.load(std::memory_order_acquire);
  if (cur->contains(symbol)) return false;
  slots_.push_back(std::make_unique<Slot>(this));
  auto next = std::make_unique<Table>(*cur);
  next->emplace(symbol, slots_.back().get());
  tables_.push_back(std::move(next));
  table_.store(tables_.back().get(), std::memory_order_release);
  return true;
}

bool Exchange::has_symbol(const std::string& symbol) const {
  return table_.load(std::memory_order_acquire)->contains(symbol);
}

std::vector<std::string> Exchange::symbols() const {
  const Table* t = table_.load(std::memory_order_acquire);
  std::vector<std::string> out;
  out.reserve(t->size());
  for (const auto& [s, _] : *t) out.push_back(s);
  std::sort(out.begin(), out.end());
  return out;
}

Exchange::Slot* Exchange::slot(const std::string& symbol) const {
  const Table* t = table_.load(std::memory_order_acquire);
  auto it = t->find(symbol);
  return it == t->end() ? nullptr : it->second;
}

ExecutionReport Exchange::submit(const std::string& symbol, const OrderRequest& req) {
  Slot* s = slot(symbol);
  if (s == nullptr) {
    ExecutionReport rep;
    rep.order_id = req.id;
    rep.status = OrderStatus::Rejected;
    rep.reject_reason = RejectReason::UnknownSymbol;
    return rep;
  }
  std::lock_guard lock(s->mu);
  return s->book.submit(req);
}

CancelResult Exchange::cancel(const std::string& symbol, OrderId id) {
  Slot* s = slot(symbol);
  if (s == nullptr) {
    CancelResult r;
    r.order_id = id;
    r.reject_reason = RejectReason::UnknownSymbol;
    return r;
  }
  std::lock_guard lock(s->mu);
  return s->book.cancel(id);
}

ExecutionReport Exchange::restore(const std::string& symbol, const OrderRequest& req, Qty original_qty) {
  Slot* s = slot(symbol);
  if (s == nullptr) {
    ExecutionReport rep;
    rep.order_id = req.id;
    rep.status = OrderStatus::Rejected;
    rep.reject_reason = RejectReason::UnknownSymbol;
    return rep;
  }
  std::lock_guard lock(s->mu);
  return s->book.restore(req, original_qty);
}

bool Exchange::reset_symbol(const std::string& symbol) {
  Slot* s = slot(symbol);
  if (s == nullptr) return false;
  std::lock_guard lock(s->mu);
  for (const auto& o : s->book.orders()) s->book.cancel(o.id);
  return true;
}

BookSnapshot Exchange::snapshot(const std::string& symbol, std::size_t levels) const {
  BookSnapshot snap;
  snap.symbol = symbol;
  Slot* s = slot(symbol);
  if (s == nullptr) return snap;
  std::lock_guard lock(s->mu);
  snap.best_bid = s->book.best_bid();
  snap.best_ask = s->book.best_ask();
  snap.bids = s->book.bid_depth(levels);
  snap.asks = s->book.ask_depth(levels);
  snap.order_count = s->book.order_count();
  snap.sequence = s->book.sequence();
  return snap;
}

std::optional<OrderView> Exchange::find(const std::string& symbol, OrderId id) const {
  Slot* s = slot(symbol);
  if (s == nullptr) return std::nullopt;
  std::lock_guard lock(s->mu);
  return s->book.find(id);
}

std::vector<OrderView> Exchange::orders(const std::string& symbol) const {
  Slot* s = slot(symbol);
  if (s == nullptr) return {};
  std::lock_guard lock(s->mu);
  return s->book.orders();
}

bool Exchange::check_invariants(const std::string& symbol) const {
  Slot* s = slot(symbol);
  if (s == nullptr) return false;
  std::lock_guard lock(s->mu);
  return s->book.check_invariants();
}

}  // namespace tradecore
