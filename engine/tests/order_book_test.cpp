#include <gtest/gtest.h>

#include "test_helpers.hpp"

using namespace tradecore;
using namespace tc_test;

namespace {
constexpr auto B = Side::Buy;
constexpr auto S = Side::Sell;

class OrderBookTest : public ::testing::Test {
 protected:
  void TearDown() override { EXPECT_TRUE(book.check_invariants()); }
  OrderBook book;
};
}  // namespace

// ---------------------------------------------------------------- validation

TEST_F(OrderBookTest, RejectsZeroAndNegativeQuantity) {
  EXPECT_EQ(book.submit(limit(1, 1, B, 100, 0)).reject_reason, RejectReason::InvalidQuantity);
  EXPECT_EQ(book.submit(limit(2, 1, B, 100, -5)).reject_reason, RejectReason::InvalidQuantity);
  EXPECT_EQ(book.submit(limit(3, 1, B, 100, kMaxQty + 1)).reject_reason, RejectReason::InvalidQuantity);
  EXPECT_EQ(book.order_count(), 0u);
}

TEST_F(OrderBookTest, RejectsInvalidLimitPrices) {
  EXPECT_EQ(book.submit(limit(1, 1, B, 0, 10)).reject_reason, RejectReason::InvalidPrice);
  EXPECT_EQ(book.submit(limit(2, 1, S, -1, 10)).reject_reason, RejectReason::InvalidPrice);
  EXPECT_EQ(book.submit(limit(3, 1, S, kMaxPrice + 1, 10)).reject_reason, RejectReason::InvalidPrice);
  auto r = book.submit(limit(4, 1, B, kMaxPrice, kMaxQty));  // boundary is accepted
  EXPECT_EQ(r.status, OrderStatus::New);
}

TEST_F(OrderBookTest, RejectsDuplicateRestingOrderId) {
  book.submit(limit(1, 1, B, 100, 10));
  auto r = book.submit(limit(1, 2, B, 101, 10));
  EXPECT_EQ(r.status, OrderStatus::Rejected);
  EXPECT_EQ(r.reject_reason, RejectReason::DuplicateOrderId);
  EXPECT_EQ(book.order_count(), 1u);
}

// ---------------------------------------------------------------- resting

TEST_F(OrderBookTest, NonCrossingOrdersRestAndSetBestPrices) {
  EXPECT_EQ(book.submit(limit(1, 1, B, 9900, 10)).status, OrderStatus::New);
  EXPECT_EQ(book.submit(limit(2, 2, S, 10100, 5)).status, OrderStatus::New);
  EXPECT_EQ(book.best_bid(), 9900);
  EXPECT_EQ(book.best_ask(), 10100);
  EXPECT_EQ(book.spread(), 200);
  EXPECT_EQ(book.order_count(), 2u);
}

TEST_F(OrderBookTest, EmptyBookHasNoBestPricesOrSpread) {
  EXPECT_FALSE(book.best_bid().has_value());
  EXPECT_FALSE(book.best_ask().has_value());
  EXPECT_FALSE(book.spread().has_value());
}

TEST_F(OrderBookTest, DepthAggregatesQuantityPerLevelInPriceOrder) {
  book.submit(limit(1, 1, B, 100, 10));
  book.submit(limit(2, 2, B, 100, 15));
  book.submit(limit(3, 3, B, 102, 7));
  book.submit(limit(4, 4, B, 99, 1));
  book.submit(limit(5, 5, S, 105, 3));
  book.submit(limit(6, 6, S, 104, 4));
  auto bids = book.bid_depth(10);
  ASSERT_EQ(bids.size(), 3u);
  EXPECT_EQ(bids[0].price, 102);
  EXPECT_EQ(bids[1].price, 100);
  EXPECT_EQ(bids[1].qty, 25);
  EXPECT_EQ(bids[1].orders, 2u);
  EXPECT_EQ(bids[2].price, 99);
  auto asks = book.ask_depth(1);
  ASSERT_EQ(asks.size(), 1u);
  EXPECT_EQ(asks[0].price, 104);
}

// ---------------------------------------------------------------- price priority

TEST_F(OrderBookTest, HighestBidMatchesFirst) {
  book.submit(limit(1, 1, B, 100, 10));
  book.submit(limit(2, 2, B, 102, 10));
  book.submit(limit(3, 3, B, 101, 10));
  auto r = book.submit(limit(4, 9, S, 100, 10));
  ASSERT_EQ(r.trades.size(), 1u);
  EXPECT_EQ(r.trades[0].buy_order_id, 2u);
  EXPECT_EQ(r.trades[0].price, 102);  // executes at resting price
}

TEST_F(OrderBookTest, LowestAskMatchesFirst) {
  book.submit(limit(1, 1, S, 105, 10));
  book.submit(limit(2, 2, S, 103, 10));
  book.submit(limit(3, 3, S, 104, 10));
  auto r = book.submit(limit(4, 9, B, 110, 10));
  ASSERT_EQ(r.trades.size(), 1u);
  EXPECT_EQ(r.trades[0].sell_order_id, 2u);
  EXPECT_EQ(r.trades[0].price, 103);
}

// ---------------------------------------------------------------- time priority

TEST_F(OrderBookTest, EqualPriceEarliestOrderFillsFirst) {
  book.submit(limit(1, 1, S, 100, 10));
  book.submit(limit(2, 2, S, 100, 10));
  book.submit(limit(3, 3, S, 100, 10));
  auto r = book.submit(limit(4, 9, B, 100, 15));
  ASSERT_EQ(r.trades.size(), 2u);
  EXPECT_EQ(r.trades[0].sell_order_id, 1u);
  EXPECT_EQ(r.trades[0].qty, 10);
  EXPECT_EQ(r.trades[1].sell_order_id, 2u);
  EXPECT_EQ(r.trades[1].qty, 5);
  EXPECT_EQ(book.find(2)->remaining_qty, 5);
  EXPECT_EQ(book.find(3)->remaining_qty, 10);
}

TEST_F(OrderBookTest, PartiallyFilledOrderKeepsItsTimePriority) {
  book.submit(limit(1, 1, B, 100, 10));
  book.submit(limit(2, 2, B, 100, 10));
  book.submit(limit(3, 9, S, 100, 4));   // order 1 now has 6 left, still first
  auto r = book.submit(limit(4, 8, S, 100, 6));
  ASSERT_EQ(r.trades.size(), 1u);
  EXPECT_EQ(r.trades[0].buy_order_id, 1u);
  EXPECT_FALSE(book.find(1).has_value());
  EXPECT_EQ(book.find(2)->remaining_qty, 10);
}

TEST_F(OrderBookTest, CancelledOrderLosesPlaceAndOthersKeepOrder) {
  book.submit(limit(1, 1, S, 100, 5));
  book.submit(limit(2, 2, S, 100, 5));
  book.submit(limit(3, 3, S, 100, 5));
  ASSERT_TRUE(book.cancel(2).ok);
  auto r = book.submit(limit(4, 9, B, 100, 10));
  ASSERT_EQ(r.trades.size(), 2u);
  EXPECT_EQ(r.trades[0].sell_order_id, 1u);
  EXPECT_EQ(r.trades[1].sell_order_id, 3u);
}

// ---------------------------------------------------------------- fills

TEST_F(OrderBookTest, IncomingOrderFullyFilled) {
  book.submit(limit(1, 1, S, 100, 10));
  auto r = book.submit(limit(2, 2, B, 100, 10));
  EXPECT_EQ(r.status, OrderStatus::Filled);
  EXPECT_EQ(r.filled_qty, 10);
  EXPECT_EQ(r.remaining_qty, 0);
  EXPECT_EQ(book.order_count(), 0u);
  EXPECT_FALSE(book.best_ask().has_value());
}

TEST_F(OrderBookTest, IncomingOrderPartiallyFilledRestsRemainder) {
  book.submit(limit(1, 1, S, 100, 4));
  auto r = book.submit(limit(2, 2, B, 101, 10));
  EXPECT_EQ(r.status, OrderStatus::PartiallyFilled);
  EXPECT_EQ(r.filled_qty, 4);
  EXPECT_EQ(r.remaining_qty, 6);
  EXPECT_EQ(book.best_bid(), 101);  // remainder rests at its own limit
  EXPECT_FALSE(book.best_ask().has_value());
  EXPECT_EQ(book.find(2)->original_qty, 10);
}

TEST_F(OrderBookTest, RestingOrderPartiallyFilled) {
  book.submit(limit(1, 1, S, 100, 10));
  auto r = book.submit(limit(2, 2, B, 100, 3));
  EXPECT_EQ(r.status, OrderStatus::Filled);
  auto o = book.find(1);
  ASSERT_TRUE(o.has_value());
  EXPECT_EQ(o->remaining_qty, 7);
  EXPECT_EQ(book.ask_depth(1)[0].qty, 7);
}

TEST_F(OrderBookTest, SweepsMultipleLevelsAndStopsAtLimit) {
  book.submit(limit(1, 1, S, 100, 5));
  book.submit(limit(2, 2, S, 101, 5));
  book.submit(limit(3, 3, S, 102, 5));
  book.submit(limit(4, 4, S, 103, 5));
  auto r = book.submit(limit(5, 9, B, 102, 20));
  ASSERT_EQ(r.trades.size(), 3u);
  EXPECT_EQ(r.trades[0].price, 100);
  EXPECT_EQ(r.trades[1].price, 101);
  EXPECT_EQ(r.trades[2].price, 102);
  EXPECT_EQ(r.filled_qty, 15);
  EXPECT_EQ(r.remaining_qty, 5);
  EXPECT_EQ(book.best_bid(), 102);
  EXPECT_EQ(book.best_ask(), 103);
}

TEST_F(OrderBookTest, NeverExecutesWorseThanLimit) {
  book.submit(limit(1, 1, S, 101, 10));
  auto r = book.submit(limit(2, 2, B, 100, 10));
  EXPECT_TRUE(r.trades.empty());
  EXPECT_EQ(r.status, OrderStatus::New);
  book.submit(limit(3, 3, B, 99, 10));
  auto s = book.submit(limit(4, 4, S, 101, 10));
  EXPECT_TRUE(s.trades.empty());
}

TEST_F(OrderBookTest, TradesCarryBothSidesAndUniqueIncreasingIds) {
  book.submit(limit(1, 11, S, 100, 2));
  book.submit(limit(2, 12, S, 100, 2));
  auto r = book.submit(limit(3, 13, B, 100, 4));
  ASSERT_EQ(r.trades.size(), 2u);
  EXPECT_LT(r.trades[0].id, r.trades[1].id);
  EXPECT_EQ(r.trades[0].buyer, 13u);
  EXPECT_EQ(r.trades[0].seller, 11u);
  EXPECT_EQ(r.trades[1].seller, 12u);
  EXPECT_EQ(r.trades[0].aggressor, B);
}

// ---------------------------------------------------------------- market / IOC

TEST_F(OrderBookTest, MarketBuySweepsAndCancelsRemainder) {
  book.submit(limit(1, 1, S, 100, 5));
  book.submit(limit(2, 2, S, 150, 5));
  auto r = book.submit(market(3, 9, B, 20));
  EXPECT_EQ(r.filled_qty, 10);
  EXPECT_EQ(r.cancelled_qty, 10);
  EXPECT_EQ(r.status, OrderStatus::Cancelled);
  EXPECT_EQ(book.order_count(), 0u);  // market orders never rest
}

TEST_F(OrderBookTest, MarketOrderFullyFilledReportsFilled) {
  book.submit(limit(1, 1, B, 100, 50));
  auto r = book.submit(market(2, 9, S, 20));
  EXPECT_EQ(r.status, OrderStatus::Filled);
  EXPECT_EQ(book.find(1)->remaining_qty, 30);
}

TEST_F(OrderBookTest, MarketOrderOnEmptyBookIsCancelledNoLiquidity) {
  auto r = book.submit(market(1, 9, B, 10));
  EXPECT_EQ(r.status, OrderStatus::Cancelled);
  EXPECT_EQ(r.reject_reason, RejectReason::NoLiquidity);
  EXPECT_EQ(r.cancelled_qty, 10);
}

TEST_F(OrderBookTest, MarketProtectionPriceBoundsExecution) {
  book.submit(limit(1, 1, S, 100, 5));
  book.submit(limit(2, 2, S, 106, 5));
  auto r = book.submit(market(3, 9, B, 10, /*protection=*/105));
  EXPECT_EQ(r.filled_qty, 5);
  EXPECT_EQ(r.cancelled_qty, 5);
  EXPECT_EQ(book.best_ask(), 106);
}

TEST_F(OrderBookTest, IocLimitNeverRests) {
  book.submit(limit(1, 1, S, 100, 3));
  auto r = book.submit(limit(2, 2, B, 100, 10, TimeInForce::IOC));
  EXPECT_EQ(r.filled_qty, 3);
  EXPECT_EQ(r.cancelled_qty, 7);
  EXPECT_EQ(book.order_count(), 0u);
}

// ---------------------------------------------------------------- cancel

TEST_F(OrderBookTest, CancelRestingOrder) {
  book.submit(limit(1, 1, B, 100, 10));
  auto c = book.cancel(1);
  EXPECT_TRUE(c.ok);
  EXPECT_EQ(c.cancelled_qty, 10);
  EXPECT_EQ(book.order_count(), 0u);
  EXPECT_FALSE(book.best_bid().has_value());  // empty level removed
}

TEST_F(OrderBookTest, CancelPartiallyFilledOrderReturnsOnlyRemainder) {
  book.submit(limit(1, 1, B, 100, 10));
  book.submit(limit(2, 2, S, 100, 4));
  auto c = book.cancel(1);
  EXPECT_TRUE(c.ok);
  EXPECT_EQ(c.cancelled_qty, 6);
  EXPECT_EQ(c.filled_qty, 4);
}

TEST_F(OrderBookTest, CancelUnknownOrFilledOrCancelledTwiceFails) {
  EXPECT_EQ(book.cancel(42).reject_reason, RejectReason::UnknownOrder);
  book.submit(limit(1, 1, B, 100, 10));
  book.submit(limit(2, 2, S, 100, 10));
  EXPECT_FALSE(book.cancel(1).ok);  // already filled
  book.submit(limit(3, 1, B, 100, 10));
  EXPECT_TRUE(book.cancel(3).ok);
  EXPECT_FALSE(book.cancel(3).ok);
}

TEST_F(OrderBookTest, CancelMiddleOfLevelKeepsListConsistent) {
  for (OrderId i = 1; i <= 5; ++i) book.submit(limit(i, i, B, 100, 1));
  EXPECT_TRUE(book.cancel(3).ok);
  EXPECT_TRUE(book.cancel(1).ok);
  EXPECT_TRUE(book.cancel(5).ok);
  auto lvl = book.bid_depth(1);
  EXPECT_EQ(lvl[0].qty, 2);
  EXPECT_EQ(lvl[0].orders, 2u);
  EXPECT_TRUE(book.check_invariants());
}

// ---------------------------------------------------------------- self trade

TEST_F(OrderBookTest, SelfTradePreventionCancelsRestingOrder) {
  book.submit(limit(1, 7, S, 100, 5));   // user 7's own ask
  book.submit(limit(2, 8, S, 100, 5));
  auto r = book.submit(limit(3, 7, B, 100, 5));
  ASSERT_EQ(r.self_trade_cancelled.size(), 1u);
  EXPECT_EQ(r.self_trade_cancelled[0], 1u);
  EXPECT_EQ(r.self_trade_cancelled_qty[0], 5);
  ASSERT_EQ(r.trades.size(), 1u);
  EXPECT_EQ(r.trades[0].seller, 8u);
  EXPECT_NE(r.trades[0].buyer, r.trades[0].seller);
  EXPECT_FALSE(book.find(1).has_value());
}

// ---------------------------------------------------------------- restore

TEST_F(OrderBookTest, RestorePreservesPriorityAndFilledQuantity) {
  EXPECT_EQ(book.restore(limit(10, 1, S, 100, 4), 10).status, OrderStatus::PartiallyFilled);
  EXPECT_EQ(book.restore(limit(11, 2, S, 100, 5), 5).status, OrderStatus::New);
  auto r = book.submit(limit(12, 3, B, 100, 4));
  ASSERT_EQ(r.trades.size(), 1u);
  EXPECT_EQ(r.trades[0].sell_order_id, 10u);
}

TEST_F(OrderBookTest, RestoreRejectsCrossingOrders) {
  book.restore(limit(1, 1, S, 100, 5), 5);
  EXPECT_EQ(book.restore(limit(2, 2, B, 100, 5), 5).reject_reason, RejectReason::WouldCrossOnRestore);
  EXPECT_EQ(book.restore(limit(3, 2, B, 99, 5), 4).reject_reason, RejectReason::InvalidQuantity);
}
