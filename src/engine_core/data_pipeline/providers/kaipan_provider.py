"""Rate-limited, bounded Kaipan protocol adapter; the client is always injected."""
from __future__ import annotations

import re
import inspect
import threading
import time
from concurrent.futures import CancelledError, FIRST_COMPLETED, ThreadPoolExecutor, as_completed, wait
from typing import Any, Callable, Iterable, Mapping, Sequence


class ProviderCircuitOpen(RuntimeError):
    pass


def _code(value: Any) -> str | None:
    match = re.search(r"(\d{6})$", str(value or "").strip())
    return match.group(1) if match else None


def _pool_rows(response: Any) -> list[list[Any]]:
    if not isinstance(response, Mapping) or not isinstance(response.get("info"), (list, tuple)):
        raise ValueError("kaipan_unexpected_pool_shape")
    result = []
    for page in response["info"]:
        if isinstance(page, (list, tuple)):
            result.extend(row for row in page if isinstance(row, (list, tuple)) and len(row) >= 1)
    return result


def _list_rows(response: Any) -> list[Any]:
    if isinstance(response, Mapping):
        for key in ("list", "List", "data", "info"):
            value = response.get(key)
            if isinstance(value, (list, tuple)):
                return list(value)
        raise ValueError("kaipan_unexpected_list_shape")
    if isinstance(response, (list, tuple)):
        return list(response)
    raise ValueError("kaipan_unexpected_list_shape")


class KaipanProvider:
    def __init__(self, client: Any, *, plate_codes: Iterable[str] = (), symbols: Iterable[str] = (),
                 plate_classes: Mapping[str, str] | None = None, max_requests: int = 30,
                 min_interval_seconds: float = 10, sleep_fn: Callable[[float], None] = time.sleep,
                 monotonic_fn: Callable[[], float] = time.monotonic):
        self.client = client
        self.plate_codes = tuple(dict.fromkeys(str(code) for code in plate_codes))
        self.symbols = tuple(dict.fromkeys(str(symbol).zfill(6) for symbol in symbols))
        self.plate_classes = dict(plate_classes or {})
        self.max_requests = max(1, int(max_requests))
        self.min_interval_seconds = max(0.2, float(min_interval_seconds))
        self.sleep_fn, self.monotonic_fn = sleep_fn, monotonic_fn
        self._requests = 0
        self._last_request: float | None = None
        self._tripped = False
        self._request_lock = threading.Lock()

    def _client_method(self, *names: str) -> Callable[..., Any]:
        for name in names:
            method = getattr(self.client, name, None)
            if callable(method):
                return method
        raise AttributeError(f"kaipan_method_unavailable:{names[0]}")

    def _call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        # Reserve request slots under a lock, but allow the HTTP calls to overlap.
        # This keeps the configured request spacing while bounding member fetch
        # concurrency independently.
        with self._request_lock:
            if self._tripped:
                raise ProviderCircuitOpen("kaipan_circuit_open")
            if self._requests >= self.max_requests:
                raise RuntimeError("kaipan_request_limit")
            if self._last_request is not None:
                wait = self.min_interval_seconds - (self.monotonic_fn() - self._last_request)
                if wait > 0:
                    self.sleep_fn(wait)
            self._requests += 1
            self._last_request = self.monotonic_fn()
        try:
            value = fn(*args, **kwargs)
        except Exception as exc:
            if any(token in str(exc).lower() for token in ("403", "forbidden", "captcha", "anti-bot")):
                with self._request_lock:
                    self._tripped = True
                raise ProviderCircuitOpen("kaipan_provider_blocked:403") from None
            raise RuntimeError(f"kaipan_request_failed:{type(exc).__name__}") from None
        if isinstance(value, Mapping) and (value.get("status_code") == 403 or
                str(value.get("error", "")).lower() in {"403", "forbidden"}):
            with self._request_lock:
                self._tripped = True
            raise ProviderCircuitOpen("kaipan_provider_blocked:403")
        if value is None or value == [] or value == {}:
            with self._request_lock:
                self._tripped = True
            raise ProviderCircuitOpen("kaipan_empty_response")
        return value

    def limit_up_pool(self, trade_date: str, *, max_levels: int = 10,
                      context: Any = None, not_ready_ok: bool = False) -> dict[str, Any]:
        """Walk getHisBans level by level.  Besides the legacy ``rows`` it returns ``pages`` (level -> every
        positional record plus the date string the vendor echoes in ``info``) so no field is thrown away (C580).
        ``not_ready_ok``: errcode 1020 at level 1 (day not published yet) returns empty ``pages`` instead of raising."""
        rows, seen = [], set()
        pages: dict[int, dict[str, Any]] = {}
        for level in range(1, max_levels + 1):
            try:
                response = self._call(self.client.get_his_bans, trade_date, level)
            except ProviderCircuitOpen as exc:
                if level > 1 and str(exc) == "kaipan_empty_response":
                    self._tripped = False  # no stocks at this board level: end of ladder, not a block
                    break
                raise
            except RuntimeError as exc:
                if level > 1 and str(exc) == "kaipan_request_failed:TypeError":
                    break  # SDK returns None past the highest populated level
                raise
            if (level > 1 and isinstance(response, Mapping) and "info" not in response
                    and str(response.get("errcode")) == "1020"):
                break  # real Kaipan 2026-10-20: errcode 1020 past the highest populated level
            if (level == 1 and not_ready_ok and isinstance(response, Mapping) and "info" not in response
                    and str(response.get("errcode")) == "1020"):
                break  # real Kaipan 2026-10-28: the day is not published yet (D+1 00:30)
            echo = None
            if isinstance(response, Mapping) and isinstance(response.get("info"), (list, tuple)):
                echo = next((item for item in response["info"] if isinstance(item, str)
                             and re.fullmatch(r"\d{4}-\d{2}-\d{2}", item)), None)
            page_records = _pool_rows(response)
            pages[level] = {"records": [list(raw) for raw in page_records], "date_echo": echo}
            for raw in page_records:
                # The legacy pool contract requires the complete positional
                # record (16 fields). Short tuples are metadata/noise and must
                # not become partially trusted pool members.
                if len(raw) < 16:
                    continue
                symbol = _code(raw[0])
                if not symbol or symbol in seen:
                    continue
                seen.add(symbol)
                rows.append({"symbol": symbol, "name": str(raw[1]) if len(raw) > 1 else None,
                             "lb_days": level, "in_legacy_pool": True, "trade_date": trade_date})
        return {"rows": rows, "expected_count": len(seen), "request_count": self._requests, "pages": pages}

    def plate_members(self, trade_date: str, *, context: Any = None,
                      page_size: int = 60, concurrency: int = 4,
                      max_initial_failures: int | None = 10) -> dict[str, Any]:
        if not self.plate_codes:
            raise ValueError("kaipan_plate_codes_required")
        completed: dict[str, list[dict[str, Any]]] = {}
        pending = list(self.plate_codes)
        failures: dict[str, str] = {}
        failure_messages: dict[str, str] = {}
        aborted = threading.Event()
        queried: set[str] = set()
        queried_lock = threading.Lock()

        def fetch_plate(plate: str) -> list[dict[str, Any]]:
            plate_rows: list[dict[str, Any]] = []
            index = 0
            while True:
                if aborted.is_set():
                    raise CancelledError()
                with queried_lock:
                    queried.add(plate)
                response = self._call(self._client_method("get_his_plate_ids", "getHisPlateIds"),
                                      plate, trade_date, str(index), str(page_size))
                if (isinstance(response, Mapping) and "errcode" in response
                        and str(response["errcode"]) != "0"):
                    raise ValueError(f"kaipan_plate_members_errcode:{response['errcode']}")
                page = _list_rows(response)
                for raw in page:
                    if not isinstance(raw, (list, tuple)) or len(raw) < 1:
                        continue
                    symbol = _code(raw[0])
                    if symbol:
                        plate_rows.append({"plate_code": plate, "symbol": symbol,
                                           "plate_class": self.plate_classes.get(plate, "UNKNOWN"),
                                           "plate_member_label": raw[4] if len(raw) > 4 else None,
                                           "trade_date": trade_date})
                count = response.get("Count") if isinstance(response, Mapping) else None
                index += len(page)
                if count is not None and index >= int(count):
                    break
                if not page:
                    if count is not None and index < int(count):
                        raise ValueError("kaipan_plate_member_count_mismatch")
                    break
                if count is None and len(page) < page_size:
                    break
            return plate_rows

        workers = max(1, min(4, int(concurrency)))
        plates = iter(pending)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {}

            def fill_workers() -> None:
                while len(futures) < workers and not aborted.is_set():
                    plate = next(plates, None)
                    if plate is None:
                        break
                    futures[executor.submit(fetch_plate, plate)] = plate

            fill_workers()
            while futures:
                done, _ = wait(futures, return_when=FIRST_COMPLETED)
                for future in done:
                    plate = futures.pop(future)
                    try:
                        completed[plate] = future.result()
                    except CancelledError:
                        pass
                    except Exception as exc:
                        failures[plate] = type(exc).__name__
                        if isinstance(exc, ValueError) and str(exc).startswith("kaipan_plate_members_errcode:"):
                            failure_messages[plate] = str(exc)
                if (not completed and max_initial_failures is not None and max_initial_failures > 0
                        and len(failures) >= max_initial_failures):
                    aborted.set()
                    for future in futures:
                        future.cancel()
                fill_workers()
        rows = [row for plate in self.plate_codes for row in completed.get(plate, ())]
        failed_plates = [{"plate_code": plate, "error_type": failures[plate],
                          **({"error_message": failure_messages[plate]} if plate in failure_messages else {})}
                         for plate in self.plate_codes if plate in failures]
        partial = bool(failed_plates or len(completed) != len(self.plate_codes))
        return {"rows": rows, "expected_count": len(rows), "partial": partial,
                "queried_plate_count": len(queried),
                "completed_plate_count": len(completed),
                "failed_plates": failed_plates,
                "unqueried_plate_count": max(0, len(self.plate_codes) - len(completed)),
                "request_count": self._requests, "aborted_early": aborted.is_set()}

    def hot_plates(self, trade_date: str, *, request_date: str | None = None,
                   context: Any = None,
                   page_size: int = 50, max_pages: int = 5) -> dict[str, Any]:
        if page_size < 1 or max_pages < 1:
            raise ValueError("kaipan_hot_plates_page_bounds_invalid")
        api_date = trade_date if request_date is None else request_date
        started = self.monotonic_fn()
        method = self._client_method("get_his_plates", "getHisPlates")
        pages, source_rows = [], []
        response_total = None
        for page_number in range(max_pages):
            response = self._call(method, api_date, str(page_number * page_size), str(page_size))
            if not isinstance(response, Mapping):
                raise ValueError("kaipan_hot_plates_response_shape")
            response_days = response.get("Day")
            if not isinstance(response_days, (list, tuple, set)):
                response_days = [response_days]
            normalized_days = {str(day)[:10] for day in response_days if day is not None}
            if trade_date and trade_date not in normalized_days:
                raise ValueError("kaipan_hot_plates_response_date_mismatch")
            raw_total = response.get("Total", response.get("Count"))
            try:
                page_total = int(raw_total)
            except (TypeError, ValueError):
                raise ValueError("kaipan_hot_plates_total_missing") from None
            if page_total < 0 or (response_total is not None and response_total != page_total):
                raise ValueError("kaipan_hot_plates_total_mismatch")
            response_total = page_total
            page_rows = _list_rows(response)
            source_rows.extend(page_rows[:page_size])
            pages.append(response)
            if len(source_rows) >= response_total or len(page_rows) < page_size:
                break

        first_response = pages[0]
        response_metadata = {key: first_response.get(key) for key in ("Time", "Min", "Max", "Day")
                             if first_response.get(key) is not None}
        elapsed_ms = max(0, int((self.monotonic_fn() - started) * 1000))
        captured_at = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
        rows = []
        for raw in source_rows[:page_size * max_pages]:
            if isinstance(raw, Mapping):
                row = dict(raw)
                code = _code(row.get("plate_code", row.get("code")))
                row["plate_code"] = code
            elif isinstance(raw, (list, tuple)) and raw:
                row = {"plate_code": _code(raw[0]), "name": raw[1] if len(raw) > 1 else None,
                       "strength": raw[2] if len(raw) > 2 else None,
                       "change_pct": raw[3] if len(raw) > 3 else None,
                       "amount_yuan": raw[5] if len(raw) > 5 else None}
            else:
                continue
            row["trade_date"] = trade_date
            row["captured_at"] = captured_at
            row["available_at"] = captured_at
            rows.append(row)
        aggregate_response = dict(first_response)
        row_key = next((key for key in ("list", "List", "data", "info")
                        if isinstance(first_response.get(key), (list, tuple))), "list")
        aggregate_response[row_key] = source_rows
        return {"rows": rows, "expected_count": response_total, "coverage_count": len(rows),
                "coverage_denominator": response_total, "response_total": response_total,
                "page_size": page_size, "pages_received": len(pages),
                "expected_pages": (response_total + page_size - 1) // page_size,
                "partial": len(rows) < response_total,
                "request_count": self._requests,
                "requested_date": trade_date, "requested_api_date": api_date,
                "response_time": response_metadata.get("Time"),
                "response_min": response_metadata.get("Min"),
                "response_max": response_metadata.get("Max"),
                "response_day": response_metadata.get("Day"),
                "fetched_at": captured_at, "available_at": captured_at,
                "raw_response": aggregate_response,
                "response_pages": len(pages),
                "provider_attempt": {"provider": "kaipan_getHisPlates", "result": "SUCCESS",
                                     "elapsed_ms": elapsed_ms,
                                     "reason": "paged_response" if len(pages) > 1 else "single_response",
                                     "row_count": len(rows)}}

    def plate_minutes(self, plate_code: str, trade_date: str, *, context: Any = None) -> dict[str, Any]:
        code = _code(plate_code)
        if code is None:
            raise ValueError("kaipan_plate_code_invalid")
        response = self._call(self._client_method("get_his_plate_mins", "getHisPlateMins"),
                              code, trade_date)
        if not isinstance(response, Mapping):
            raise ValueError("kaipan_unexpected_plate_minutes_shape")
        trend = response.get("trend")
        if not isinstance(trend, (list, tuple)):
            raise ValueError("kaipan_unexpected_plate_minutes_shape")
        rows = []
        for index, point in enumerate(trend):
            if not isinstance(point, (list, tuple)) or len(point) < 2:
                continue
            rows.append({"plate_code": code, "trade_date": trade_date,
                         "time": str(point[0]), "event_time": f"{trade_date}T{point[0]}:00+08:00",
                         "minute_index": index, "price": point[1],
                         "volume": point[2] if len(point) > 2 else None,
                         "amount": point[3] if len(point) > 3 else None})
        metadata = {key: response.get(key) for key in
                    ("begin_px", "hprice", "lprice", "preclose_px", "day")
                    if response.get(key) is not None}
        return {"rows": rows, "expected_count": len(trend), "request_count": self._requests,
                "requested_date": trade_date, "plate_code": code, "metadata": metadata,
                "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())}

    def limit_reasons(self, trade_date: str, *, context: Any = None,
                      symbols: Iterable[str] | None = None) -> dict[str, Any]:
        rows: list[dict[str, Any]] = []
        done: set[str] = set()
        # Every production request is explicitly st=200 so later limit-ups cannot hide the target-day record.
        overwritten: set[str] = set()
        requested = tuple(symbols if symbols is not None else self.symbols)
        requested_set = {str(symbol).zfill(6) for symbol in requested}
        queried_now = 0
        errors: list[dict[str, str]] = []
        for raw_symbol in requested:
            symbol = str(raw_symbol).zfill(6)
            if symbol in done:
                continue
            if self._requests >= self.max_requests:
                break
            method = self._client_method("get_ban_reasons", "getBanReasons")
            try:
                parameters = inspect.signature(method).parameters.values()
                accepts_st = any(item.name == "st" or item.kind == inspect.Parameter.VAR_KEYWORD
                                 for item in parameters)
            except (TypeError, ValueError):
                accepts_st = True
            if not accepts_st:
                errors.append({"symbol": symbol, "error_code": "kaipan_full_history_st_unsupported"})
                break
            try:
                response = self._call(method, symbol, st=200)
            except (RuntimeError, ValueError, AttributeError) as exc:
                errors.append({"symbol": symbol, "error_code": str(exc).split(":", 1)[0]})
                break
            queried_now += 1
            if not isinstance(response, Mapping):
                errors.append({"symbol": symbol, "error_code": "kaipan_unexpected_reason_shape"})
                break
            entries = response.get("List", response.get("list", []))
            if not isinstance(entries, (list, tuple)):
                errors.append({"symbol": symbol, "error_code": "kaipan_unexpected_reason_shape"})
                break
            kept = 0
            for entry in entries:
                if not isinstance(entry, Mapping):
                    continue
                event_date = str(entry.get("Date") or "")[:10]
                if not event_date or event_date > trade_date:
                    continue
                if str(entry.get("Type", "")) != "0":
                    continue
                kept += 1
                rows.append({"symbol": symbol, "event_date": event_date,
                             "type": str(entry.get("Type", "")), "reason": entry.get("Reason"),
                             "plate_codes": entry.get("ZSCode", []),
                             "parent_plate_code": entry.get("PZSCode"), "trade_date": trade_date})
            if entries and not kept:
                overwritten.add(symbol)
            done.add(symbol)
        remaining = [str(symbol).zfill(6) for symbol in requested if str(symbol).zfill(6) not in done]
        overwritten &= requested_set
        return {"rows": rows, "expected_count": len(requested), "coverage_count": len(done - overwritten),
                "queried_symbol_count": queried_now, "overwritten_symbol_count": len(overwritten),
                "unqueried_symbol_count": len(remaining), "partial": bool(remaining or overwritten),
                "request_count": self._requests, "errors": errors, "history_page_size": 200}

