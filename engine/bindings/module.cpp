// pybind11 bindings: exposes the C++ Exchange to Python as `tradecore_engine`.
//
// All matching happens in C++. Every call that touches a book releases the
// Python GIL (py::call_guard<py::gil_scoped_release>) so that, for example,
// two FastAPI worker threads matching different symbols really run in
// parallel. Results are converted to Python objects after the GIL is
// re-acquired.
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include "tradecore/exchange.hpp"

namespace py = pybind11;
using namespace tradecore;

PYBIND11_MODULE(tradecore_engine, m) {
  m.doc() = "TradeCore C++20 price-time priority matching engine";
  m.attr("MAX_PRICE") = kMaxPrice;
  m.attr("MAX_QTY") = kMaxQty;
  m.attr("__version__") = "1.0.0";

  py::enum_<Side>(m, "Side").value("BUY", Side::Buy).value("SELL", Side::Sell);
  py::enum_<OrderType>(m, "OrderType").value("LIMIT", OrderType::Limit).value("MARKET", OrderType::Market);
  py::enum_<TimeInForce>(m, "TimeInForce").value("GTC", TimeInForce::GTC).value("IOC", TimeInForce::IOC);
  py::enum_<OrderStatus>(m, "OrderStatus")
      .value("NEW", OrderStatus::New)
      .value("PARTIALLY_FILLED", OrderStatus::PartiallyFilled)
      .value("FILLED", OrderStatus::Filled)
      .value("CANCELLED", OrderStatus::Cancelled)
      .value("REJECTED", OrderStatus::Rejected);
  py::enum_<RejectReason>(m, "RejectReason")
      .value("NONE", RejectReason::None)
      .value("INVALID_QUANTITY", RejectReason::InvalidQuantity)
      .value("INVALID_PRICE", RejectReason::InvalidPrice)
      .value("DUPLICATE_ORDER_ID", RejectReason::DuplicateOrderId)
      .value("UNKNOWN_ORDER", RejectReason::UnknownOrder)
      .value("UNKNOWN_SYMBOL", RejectReason::UnknownSymbol)
      .value("NO_LIQUIDITY", RejectReason::NoLiquidity)
      .value("WOULD_CROSS_ON_RESTORE", RejectReason::WouldCrossOnRestore);

  py::class_<Trade>(m, "Trade")
      .def_readonly("id", &Trade::id)
      .def_readonly("buy_order_id", &Trade::buy_order_id)
      .def_readonly("sell_order_id", &Trade::sell_order_id)
      .def_readonly("buyer", &Trade::buyer)
      .def_readonly("seller", &Trade::seller)
      .def_readonly("price", &Trade::price)
      .def_readonly("qty", &Trade::qty)
      .def_readonly("aggressor", &Trade::aggressor)
      .def_readonly("seq", &Trade::seq)
      .def("__repr__", [](const Trade& t) {
        return "<Trade id=" + std::to_string(t.id) + " px=" + std::to_string(t.price) +
               " qty=" + std::to_string(t.qty) + ">";
      });

  py::class_<ExecutionReport>(m, "ExecutionReport")
      .def_readonly("order_id", &ExecutionReport::order_id)
      .def_readonly("status", &ExecutionReport::status)
      .def_readonly("reject_reason", &ExecutionReport::reject_reason)
      .def_readonly("filled_qty", &ExecutionReport::filled_qty)
      .def_readonly("remaining_qty", &ExecutionReport::remaining_qty)
      .def_readonly("cancelled_qty", &ExecutionReport::cancelled_qty)
      .def_readonly("trades", &ExecutionReport::trades)
      .def_readonly("self_trade_cancelled", &ExecutionReport::self_trade_cancelled)
      .def_readonly("self_trade_cancelled_qty", &ExecutionReport::self_trade_cancelled_qty);

  py::class_<CancelResult>(m, "CancelResult")
      .def_readonly("ok", &CancelResult::ok)
      .def_readonly("reject_reason", &CancelResult::reject_reason)
      .def_readonly("order_id", &CancelResult::order_id)
      .def_readonly("cancelled_qty", &CancelResult::cancelled_qty)
      .def_readonly("filled_qty", &CancelResult::filled_qty);

  py::class_<LevelView>(m, "Level")
      .def_readonly("price", &LevelView::price)
      .def_readonly("qty", &LevelView::qty)
      .def_readonly("orders", &LevelView::orders);

  py::class_<OrderView>(m, "RestingOrder")
      .def_readonly("id", &OrderView::id)
      .def_readonly("user", &OrderView::user)
      .def_readonly("side", &OrderView::side)
      .def_readonly("price", &OrderView::price)
      .def_readonly("original_qty", &OrderView::original_qty)
      .def_readonly("remaining_qty", &OrderView::remaining_qty)
      .def_readonly("seq", &OrderView::seq);

  py::class_<BookSnapshot>(m, "BookSnapshot")
      .def_readonly("symbol", &BookSnapshot::symbol)
      .def_readonly("best_bid", &BookSnapshot::best_bid)
      .def_readonly("best_ask", &BookSnapshot::best_ask)
      .def_readonly("bids", &BookSnapshot::bids)
      .def_readonly("asks", &BookSnapshot::asks)
      .def_readonly("order_count", &BookSnapshot::order_count)
      .def_readonly("sequence", &BookSnapshot::sequence);

  using GilRelease = py::call_guard<py::gil_scoped_release>;

  py::class_<Exchange>(m, "Exchange")
      .def(py::init<>())
      .def("add_symbol", &Exchange::add_symbol, py::arg("symbol"), GilRelease())
      .def("has_symbol", &Exchange::has_symbol, py::arg("symbol"))
      .def("symbols", &Exchange::symbols)
      .def(
          "submit",
          [](Exchange& ex, const std::string& symbol, OrderId order_id, UserId user_id, Side side, OrderType type,
             Price price, Qty qty, TimeInForce tif) {
            OrderRequest req{order_id, user_id, side, type, tif, price, qty};
            return ex.submit(symbol, req);
          },
          py::arg("symbol"), py::arg("order_id"), py::arg("user_id"), py::arg("side"), py::arg("order_type"),
          py::arg("price"), py::arg("qty"), py::arg("tif") = TimeInForce::GTC, GilRelease(),
          "Submit an order. Prices are integer ticks (cents), quantities whole shares.")
      .def("cancel", &Exchange::cancel, py::arg("symbol"), py::arg("order_id"), GilRelease())
      .def(
          "restore",
          [](Exchange& ex, const std::string& symbol, OrderId order_id, UserId user_id, Side side, Price price,
             Qty remaining_qty, Qty original_qty) {
            OrderRequest req{order_id, user_id, side, OrderType::Limit, TimeInForce::GTC, price, remaining_qty};
            return ex.restore(symbol, req, original_qty);
          },
          py::arg("symbol"), py::arg("order_id"), py::arg("user_id"), py::arg("side"), py::arg("price"),
          py::arg("remaining_qty"), py::arg("original_qty"), GilRelease())
      .def("reset_symbol", &Exchange::reset_symbol, py::arg("symbol"), GilRelease())
      .def("snapshot", &Exchange::snapshot, py::arg("symbol"), py::arg("levels") = 10, GilRelease())
      .def("find", &Exchange::find, py::arg("symbol"), py::arg("order_id"), GilRelease())
      .def("orders", &Exchange::orders, py::arg("symbol"), GilRelease())
      .def("check_invariants", &Exchange::check_invariants, py::arg("symbol"), GilRelease())
      .def("set_next_trade_id", &Exchange::set_next_trade_id, py::arg("next_id"))
      .def("peek_next_trade_id", &Exchange::peek_next_trade_id);
}
