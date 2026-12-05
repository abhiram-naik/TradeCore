// Differential test: the optimised OrderBook is compared, operation by
// operation, against a deliberately naive reference model that re-sorts the
// whole book for every order. Any difference in trades, statuses or final
// book contents fails the test. Seeds are fixed so failures are reproducible.
#include <gtest/gtest.h>

#include <algorithm>
#include <random>
#include <vector>

#include "test_helpers.hpp"

using namespace tradecore;
using namespace tc_test;

namespace {

struct RefOrder {
  OrderId id;
  UserId user;
  Side side;
  Price price;
  Qty original;
  Qty remaining;
  Sequence seq;
};

class ReferenceBook {
 public:
  ExecutionReport submit(const OrderRequest& req) {
    ExecutionReport rep;
    rep.order_id = req.id;
    if (req.qty <= 0 || req.qty > kMaxQty) return reject(rep, RejectReason::InvalidQuantity);
    if (req.type == OrderType::Limit && (req.price <= 0 || req.price > kMaxPrice))
      return reject(rep, RejectReason::InvalidPrice);
    if (req.type == OrderType::Market && (req.price < 0 || req.price > kMaxPrice))
      return reject(rep, RejectReason::InvalidPrice);
    for (auto& o : resting_)
      if (o.id == req.id) return reject(rep, RejectReason::DuplicateOrderId);

    ++seq_;
    const bool bounded = req.type == OrderType::Limit || req.price > 0;
    std::vector<RefOrder*> cands;
    for (auto& o : resting_) {
      if (o.side == req.side) continue;
      bool cross = !bounded || (req.side == Side::Buy ? o.price <= req.price : o.price >= req.price);
      if (cross) cands.push_back(&o);
    }
    std::sort(cands.begin(), cands.end(), [&](const RefOrder* a, const RefOrder* b) {
      if (a->price != b->price) return req.side == Side::Buy ? a->price < b->price : a->price > b->price;
      return a->seq < b->seq;
    });
    Qty remaining = req.qty;
    std::vector<OrderId> dead;
    for (RefOrder* o : cands) {
      if (remaining == 0) break;
      if (o->user == req.user) {
        rep.self_trade_cancelled.push_back(o->id);
        rep.self_trade_cancelled_qty.push_back(o->remaining);
        o->remaining = 0;
        continue;
      }
      Qty q = std::min(remaining, o->remaining);
      Trade t{};
      t.id = ++trade_id_;
      t.price = o->price;
      t.qty = q;
      t.aggressor = req.side;
      t.seq = seq_;
      if (req.side == Side::Buy) {
        t.buy_order_id = req.id; t.buyer = req.user; t.sell_order_id = o->id; t.seller = o->user;
      } else {
        t.buy_order_id = o->id; t.buyer = o->user; t.sell_order_id = req.id; t.seller = req.user;
      }
      rep.trades.push_back(t);
      remaining -= q;
      o->remaining -= q;
    }
    std::erase_if(resting_, [](const RefOrder& o) { return o.remaining == 0; });
    rep.filled_qty = req.qty - remaining;
    if (remaining == 0) {
      rep.status = OrderStatus::Filled;
    } else if (req.type == OrderType::Limit && req.tif == TimeInForce::GTC) {
      resting_.push_back(RefOrder{req.id, req.user, req.side, req.price, req.qty, remaining, seq_});
      rep.remaining_qty = remaining;
      rep.status = rep.filled_qty > 0 ? OrderStatus::PartiallyFilled : OrderStatus::New;
    } else {
      rep.cancelled_qty = remaining;
      rep.status = OrderStatus::Cancelled;
      if (rep.filled_qty == 0 && req.type == OrderType::Market) rep.reject_reason = RejectReason::NoLiquidity;
    }
    return rep;
  }

  CancelResult cancel(OrderId id) {
    CancelResult r;
    r.order_id = id;
    auto it = std::find_if(resting_.begin(), resting_.end(), [&](auto& o) { return o.id == id; });
    if (it == resting_.end()) {
      r.reject_reason = RejectReason::UnknownOrder;
      return r;
    }
    r.ok = true;
    r.cancelled_qty = it->remaining;
    r.filled_qty = it->original - it->remaining;
    resting_.erase(it);
    return r;
  }

  std::vector<OrderView> orders() const {
    std::vector<RefOrder> bids, asks;
    for (auto& o : resting_) (o.side == Side::Buy ? bids : asks).push_back(o);
    std::sort(bids.begin(), bids.end(), [](auto& a, auto& b) { return a.price != b.price ? a.price > b.price : a.seq < b.seq; });
    std::sort(asks.begin(), asks.end(), [](auto& a, auto& b) { return a.price != b.price ? a.price < b.price : a.seq < b.seq; });
    std::vector<OrderView> out;
    for (auto* v : {&bids, &asks})
      for (auto& o : *v) out.push_back(OrderView{o.id, o.user, o.side, o.price, o.original, o.remaining, o.seq});
    return out;
  }

  std::vector<OrderId> ids() const {
    std::vector<OrderId> v;
    for (auto& o : resting_) v.push_back(o.id);
    return v;
  }

 private:
  static ExecutionReport& reject(ExecutionReport& rep, RejectReason r) {
    rep.status = OrderStatus::Rejected;
    rep.reject_reason = r;
    return rep;
  }
  std::vector<RefOrder> resting_;
  Sequence seq_{0};
  TradeId trade_id_{0};
};

void expect_same(const ExecutionReport& a, const ExecutionReport& b, int step) {
  SCOPED_TRACE("step " + std::to_string(step));
  ASSERT_EQ(a.status, b.status);
  ASSERT_EQ(a.reject_reason, b.reject_reason);
  ASSERT_EQ(a.filled_qty, b.filled_qty);
  ASSERT_EQ(a.remaining_qty, b.remaining_qty);
  ASSERT_EQ(a.cancelled_qty, b.cancelled_qty);
  ASSERT_EQ(a.self_trade_cancelled, b.self_trade_cancelled);
  ASSERT_EQ(a.self_trade_cancelled_qty, b.self_trade_cancelled_qty);
  ASSERT_EQ(a.trades.size(), b.trades.size());
  for (std::size_t i = 0; i < a.trades.size(); ++i) {
    const auto &x = a.trades[i], &y = b.trades[i];
    ASSERT_EQ(x.id, y.id);
    ASSERT_EQ(x.buy_order_id, y.buy_order_id);
    ASSERT_EQ(x.sell_order_id, y.sell_order_id);
    ASSERT_EQ(x.buyer, y.buyer);
    ASSERT_EQ(x.seller, y.seller);
    ASSERT_EQ(x.price, y.price);
    ASSERT_EQ(x.qty, y.qty);
    ASSERT_EQ(x.seq, y.seq);
  }
}

void run_differential(std::uint32_t seed, int steps) {
  std::mt19937_64 rng(seed);
  OrderBook book;
  ReferenceBook ref;
  OrderId next_id = 1;
  auto pick = [&](int lo, int hi) { return std::uniform_int_distribution<int>(lo, hi)(rng); };

  for (int step = 0; step < steps; ++step) {
    int op = pick(0, 99);
    if (op < 20) {
      auto ids = ref.ids();
      OrderId id = ids.empty() || pick(0, 9) == 0 ? next_id + 1000 : ids[static_cast<std::size_t>(pick(0, static_cast<int>(ids.size()) - 1))];
      auto a = book.cancel(id);
      auto b = ref.cancel(id);
      ASSERT_EQ(a.ok, b.ok) << "step " << step;
      ASSERT_EQ(a.cancelled_qty, b.cancelled_qty);
      ASSERT_EQ(a.filled_qty, b.filled_qty);
    } else {
      OrderRequest req;
      req.id = next_id++;
      req.user = static_cast<UserId>(pick(1, 6));
      req.side = pick(0, 1) ? Side::Buy : Side::Sell;
      if (op < 30) {
        req.type = OrderType::Market;
        req.tif = TimeInForce::IOC;
        req.price = pick(0, 1) ? 0 : 1000 + pick(-30, 30);
      } else {
        req.type = OrderType::Limit;
        req.tif = op < 36 ? TimeInForce::IOC : TimeInForce::GTC;
        req.price = 1000 + pick(-25, 25);
        if (pick(0, 199) == 0) req.price = -1;  // occasional invalid input
      }
      req.qty = pick(1, 60);
      if (pick(0, 199) == 0) req.qty = 0;
      auto a = book.submit(req);
      auto b = ref.submit(req);
      expect_same(a, b, step);
      if (::testing::Test::HasFatalFailure()) return;
    }
    if (step % 97 == 0) ASSERT_TRUE(book.check_invariants()) << "step " << step;
  }
  ASSERT_TRUE(book.check_invariants());
  auto x = book.orders();
  auto y = ref.orders();
  ASSERT_EQ(x.size(), y.size());
  for (std::size_t i = 0; i < x.size(); ++i) {
    EXPECT_EQ(x[i].id, y[i].id);
    EXPECT_EQ(x[i].remaining_qty, y[i].remaining_qty);
    EXPECT_EQ(x[i].price, y[i].price);
  }
}

}  // namespace

class DifferentialTest : public ::testing::TestWithParam<std::uint32_t> {};

TEST_P(DifferentialTest, MatchesNaiveReferenceModel) { run_differential(GetParam(), 20000); }

INSTANTIATE_TEST_SUITE_P(Seeds, DifferentialTest, ::testing::Values(1u, 7u, 42u, 1337u, 20261205u));
