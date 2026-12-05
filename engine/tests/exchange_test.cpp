#include <gtest/gtest.h>

#include <set>

#include "test_helpers.hpp"
#include "tradecore/exchange.hpp"

using namespace tradecore;
using namespace tc_test;

TEST(ExchangeTest, UnknownSymbolIsRejected) {
  Exchange ex;
  auto r = ex.submit("NOPE", limit(1, 1, Side::Buy, 100, 1));
  EXPECT_EQ(r.status, OrderStatus::Rejected);
  EXPECT_EQ(r.reject_reason, RejectReason::UnknownSymbol);
  EXPECT_EQ(ex.cancel("NOPE", 1).reject_reason, RejectReason::UnknownSymbol);
}

TEST(ExchangeTest, AddSymbolIsIdempotentAndListed) {
  Exchange ex;
  EXPECT_TRUE(ex.add_symbol("NOVA"));
  EXPECT_FALSE(ex.add_symbol("NOVA"));
  EXPECT_TRUE(ex.add_symbol("AXON"));
  EXPECT_EQ(ex.symbols(), (std::vector<std::string>{"AXON", "NOVA"}));
}

TEST(ExchangeTest, BooksAreIndependent) {
  Exchange ex;
  ex.add_symbol("A");
  ex.add_symbol("B");
  ex.submit("A", limit(1, 1, Side::Sell, 100, 5));
  auto r = ex.submit("B", limit(2, 2, Side::Buy, 200, 5));
  EXPECT_TRUE(r.trades.empty());
  EXPECT_EQ(ex.snapshot("A", 5).best_ask, 100);
  EXPECT_EQ(ex.snapshot("B", 5).best_bid, 200);
}

TEST(ExchangeTest, TradeIdsAreGloballyUniqueAcrossSymbols) {
  Exchange ex;
  ex.add_symbol("A");
  ex.add_symbol("B");
  ex.set_next_trade_id(500);
  std::set<TradeId> ids;
  for (OrderId i = 0; i < 10; ++i) {
    const std::string sym = i % 2 ? "A" : "B";
    ex.submit(sym, limit(i * 2 + 1, 1, Side::Sell, 100, 1));
    auto r = ex.submit(sym, limit(i * 2 + 2, 2, Side::Buy, 100, 1));
    ASSERT_EQ(r.trades.size(), 1u);
    ids.insert(r.trades[0].id);
  }
  EXPECT_EQ(ids.size(), 10u);
  EXPECT_EQ(*ids.begin(), 500u);
}

TEST(ExchangeTest, ResetSymbolClearsOnlyThatBook) {
  Exchange ex;
  ex.add_symbol("A");
  ex.add_symbol("B");
  ex.submit("A", limit(1, 1, Side::Sell, 100, 5));
  ex.submit("B", limit(2, 1, Side::Sell, 100, 5));
  EXPECT_TRUE(ex.reset_symbol("A"));
  EXPECT_EQ(ex.snapshot("A", 5).order_count, 0u);
  EXPECT_EQ(ex.snapshot("B", 5).order_count, 1u);
  EXPECT_TRUE(ex.check_invariants("A"));
}

TEST(ExchangeTest, SnapshotReportsDepth) {
  Exchange ex;
  ex.add_symbol("A");
  ex.submit("A", limit(1, 1, Side::Buy, 99, 5));
  ex.submit("A", limit(2, 2, Side::Buy, 98, 7));
  ex.submit("A", limit(3, 3, Side::Sell, 101, 2));
  auto s = ex.snapshot("A", 1);
  EXPECT_EQ(s.bids.size(), 1u);
  EXPECT_EQ(s.asks.size(), 1u);
  EXPECT_EQ(s.order_count, 3u);
  EXPECT_EQ(ex.orders("A").size(), 3u);
  EXPECT_TRUE(ex.find("A", 2).has_value());
}
