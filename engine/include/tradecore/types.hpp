// TradeCore matching engine: core value types.
//
// Precision policy: every price and quantity is a signed 64-bit integer.
//   * Price  = number of ticks, 1 tick = 0.01 currency units (one cent).
//   * Qty    = whole shares.
// Notional (price * qty) is therefore in cents. With the limits enforced in
// validate() (price <= 100,000,000 ticks, qty <= 1,000,000) the largest
// notional is 1e14, far below INT64_MAX (9.2e18), so it can never overflow.
// No floating point is used anywhere in matching.
#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <vector>

namespace tradecore {

using Price = std::int64_t;
using Qty = std::int64_t;
using OrderId = std::uint64_t;
using UserId = std::uint64_t;
using TradeId = std::uint64_t;
using Sequence = std::uint64_t;

inline constexpr Price kMaxPrice = 100'000'000;  // 1,000,000.00
inline constexpr Qty kMaxQty = 1'000'000;

enum class Side : std::uint8_t { Buy, Sell };
enum class OrderType : std::uint8_t { Limit, Market };
enum class TimeInForce : std::uint8_t {
  GTC,  // good till cancelled: remainder rests on the book
  IOC   // immediate or cancel: remainder is cancelled
};

enum class OrderStatus : std::uint8_t {
  New,              // accepted, no fills, resting
  PartiallyFilled,  // some fills, remainder resting
  Filled,           // fully executed
  Cancelled,        // removed (by user, IOC remainder, or self-trade prevention)
  Rejected          // never entered the book
};

enum class RejectReason : std::uint8_t {
  None,
  InvalidQuantity,
  InvalidPrice,
  DuplicateOrderId,
  UnknownOrder,
  UnknownSymbol,
  NoLiquidity,
  WouldCrossOnRestore
};

struct OrderRequest {
  OrderId id{};
  UserId user{};
  Side side{Side::Buy};
  OrderType type{OrderType::Limit};
  TimeInForce tif{TimeInForce::GTC};
  // Limit orders: the limit price.
  // Market orders: an optional protection price (0 = unbounded). A market buy
  // never trades above it and a market sell never trades below it.
  Price price{};
  Qty qty{};
};

struct Trade {
  TradeId id{};
  OrderId buy_order_id{};
  OrderId sell_order_id{};
  UserId buyer{};
  UserId seller{};
  Price price{};  // always the resting (maker) order's price
  Qty qty{};
  Side aggressor{Side::Buy};
  Sequence seq{};
};

struct ExecutionReport {
  OrderId order_id{};
  OrderStatus status{OrderStatus::Rejected};
  RejectReason reject_reason{RejectReason::None};
  Qty filled_qty{};
  Qty remaining_qty{};    // still resting on the book after this call
  Qty cancelled_qty{};    // IOC / market remainder, or self-trade remainder
  std::vector<Trade> trades;
  // Resting orders of the same user that were removed by self-trade
  // prevention (policy: cancel resting). The caller must release their
  // reserved funds.
  std::vector<OrderId> self_trade_cancelled;
  std::vector<Qty> self_trade_cancelled_qty;
};

struct CancelResult {
  bool ok{false};
  RejectReason reject_reason{RejectReason::None};
  OrderId order_id{};
  Qty cancelled_qty{};
  Qty filled_qty{};
};

struct LevelView {
  Price price{};
  Qty qty{};
  std::uint32_t orders{};
};

struct OrderView {
  OrderId id{};
  UserId user{};
  Side side{};
  Price price{};
  Qty original_qty{};
  Qty remaining_qty{};
  Sequence seq{};
};

std::string_view to_string(Side s) noexcept;
std::string_view to_string(OrderType t) noexcept;
std::string_view to_string(TimeInForce t) noexcept;
std::string_view to_string(OrderStatus s) noexcept;
std::string_view to_string(RejectReason r) noexcept;

}  // namespace tradecore
