#pragma once
#include "tradecore/order_book.hpp"

namespace tc_test {
using namespace tradecore;

inline OrderRequest limit(OrderId id, UserId user, Side side, Price price, Qty qty,
                          TimeInForce tif = TimeInForce::GTC) {
  return OrderRequest{id, user, side, OrderType::Limit, tif, price, qty};
}
inline OrderRequest market(OrderId id, UserId user, Side side, Qty qty, Price protection = 0) {
  return OrderRequest{id, user, side, OrderType::Market, TimeInForce::IOC, protection, qty};
}
}  // namespace tc_test
