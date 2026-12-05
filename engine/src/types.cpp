#include "tradecore/types.hpp"

namespace tradecore {

std::string_view to_string(Side s) noexcept { return s == Side::Buy ? "BUY" : "SELL"; }

std::string_view to_string(OrderType t) noexcept {
  return t == OrderType::Limit ? "LIMIT" : "MARKET";
}

std::string_view to_string(TimeInForce t) noexcept { return t == TimeInForce::GTC ? "GTC" : "IOC"; }

std::string_view to_string(OrderStatus s) noexcept {
  switch (s) {
    case OrderStatus::New: return "NEW";
    case OrderStatus::PartiallyFilled: return "PARTIALLY_FILLED";
    case OrderStatus::Filled: return "FILLED";
    case OrderStatus::Cancelled: return "CANCELLED";
    case OrderStatus::Rejected: return "REJECTED";
  }
  return "UNKNOWN";
}

std::string_view to_string(RejectReason r) noexcept {
  switch (r) {
    case RejectReason::None: return "NONE";
    case RejectReason::InvalidQuantity: return "INVALID_QUANTITY";
    case RejectReason::InvalidPrice: return "INVALID_PRICE";
    case RejectReason::DuplicateOrderId: return "DUPLICATE_ORDER_ID";
    case RejectReason::UnknownOrder: return "UNKNOWN_ORDER";
    case RejectReason::UnknownSymbol: return "UNKNOWN_SYMBOL";
    case RejectReason::NoLiquidity: return "NO_LIQUIDITY";
    case RejectReason::WouldCrossOnRestore: return "WOULD_CROSS_ON_RESTORE";
  }
  return "UNKNOWN";
}

}  // namespace tradecore
