"""Test environment lifecycle: attach a real bot to the virtual backend."""

from __future__ import annotations

import asyncio
import contextvars
import copy
import inspect
import math
import weakref
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timedelta
from functools import wraps
from typing import TYPE_CHECKING, Any, Literal, TypeVar

import discord

from . import _dpy_internals
from ._clock import Clock
from ._runtime import (
    _BOT_SCOPE,
    _CLOCK_SCOPE,
    _LIVE_LOOPS,
    _attach_bot,
    _CallbackRecord,
    _current_task,
    _restore_loop,
    _Runtime,
    _WorkState,
)
from ._settlement import (
    _active_callbacks,
    _is_parked,
    _owned_tasks,
    _run_due_virtual_callbacks,
    _settle_timeout_message,
    _SettlementState,
    _virtualize_recognized_waits,
    _wakes_recognized_wait,
)
from .backend import Backend
from .backend.errors import SetupError
from .builders import GuildHandle, UserHandle, _normalize_locale
from .monetization import EntitlementHandle, SKUHandle, SubscriptionHandle, _fixture_id, _sku_ids
from .types import HttpLogEntry

if TYPE_CHECKING:
    from collections.abc import Sequence

    from .actors import MemberActor
    from .builders import ChannelHandle
    from .preview import Preview


_C = TypeVar("_C", bound=Callable[..., Any])


class Env:
    """A simulated Discord around one bot.

    Most tests get one from the pytest plugin or ``simcord.run``. Create one
    yourself only to control start and shutdown; see
    "A fixture of your own" in the fixtures guide.

    Args:
        bot: The ``discord.Client`` or ``commands.Bot`` to run.
        strict_sync: Raise ``SetupError`` when a user runs a command the bot
            never synced. With ``False``, such commands are registered on use.
        check_errors: Fail the test at shutdown if the bot raised an error the
            test didn't check.
        approved_intents: The privileged intents approved in the Developer
            Portal. ``None`` approves all three; ``discord.Intents.none()``
            approves none. This also decides REST access to message content.
        shard_count: How many shards to run, for an ``AutoShardedClient``.
        settle_timeout: Seconds each action may wait for the bot's work to
            finish.
        start_time: The simulated UTC start time, as an aware ``datetime``.
            ``None`` starts at 2026-01-01. Supported from 2015-01-01 up to,
            not including, 2154-05-15 07:35:11.104. Anything else raises
            ``SetupError``.
    """

    def __init__(
        self,
        bot: discord.Client,
        *,
        strict_sync: bool = True,
        check_errors: bool = True,
        approved_intents: discord.Intents | None = None,
        shard_count: int | None = None,
        settle_timeout: float = 5.0,
        start_time: datetime | None = None,
    ) -> None:
        self.bot = bot
        self.strict_sync = strict_sync
        self.check_errors = check_errors
        self.approved_intents = approved_intents
        self.requested_shard_count = shard_count
        self.settle_timeout = self._validate_timeout(settle_timeout, "settle_timeout")
        self.backend = Backend(clock=Clock(start_time))
        self._errors: list[BaseException] = []
        self._error_ids: set[int] = set()
        self._unhandled_error_ids: set[int] = set()
        self._errors_acknowledged = 0
        self._guilds: list[GuildHandle] = []
        self._work = _WorkState()
        self._generation = 0
        # Old SDK handles remain valid across bot restarts without retaining old caches.
        self._message_states: weakref.WeakSet[Any] = weakref.WeakSet()
        self._operation_task: asyncio.Task[Any] | None = None
        self._operation_depth = 0
        self._operation_label: str | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._runtime: _Runtime | None = None
        self._advancing = False
        self._advance_task: asyncio.Task[Any] | None = None
        self._advance_completion: asyncio.Future[None] | None = None
        self._real_advance_task: asyncio.Task[None] | None = None
        self._real_due_target: float | None = None
        self._pre_shutdown_hooks: list[Callable[[], Any]] = []
        self._pre_shutdown_task: asyncio.Task[Any] | None = None
        self._pre_shutdown_complete = False
        self._dispatch_observers: list[Callable[[Any], Any]] = []
        self._preview: Preview | None = None
        self._adapter_token: Any = None
        self._webhook_adapter: Any = None
        self._gateway_feed: Any = None
        self._shard_count, self._shard_ids = self._resolve_shards(bot)
        self._started = False
        self._last_dispatch: str | None = None
        from ._diagnostics import ACTIVE_RUN

        diagnostic_run = ACTIVE_RUN.get()
        if diagnostic_run is not None:
            diagnostic_run.register(self)

    @staticmethod
    def _validate_timeout(value: float, name: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise SetupError(f"{name} must be a finite non-negative number")
        if value < 0:
            raise SetupError(f"{name} must be a finite non-negative number")
        return float(value)

    @staticmethod
    def _validate_idle(value: float) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise SetupError("idle must be a finite positive number")
        if value <= 0:
            raise SetupError("idle must be a finite positive number")
        return float(value)

    @property
    def _virtual_time(self) -> float:
        return self.backend.clock.elapsed

    def now(self) -> datetime:
        """Return the shared aware UTC simulation instant."""
        return self.backend.clock.now()

    @contextmanager
    def time_context(self) -> Iterator[None]:
        """Select SDK UTC helpers for driver code without claiming bot work."""
        token = _CLOCK_SCOPE.set(self)
        adapter = self._webhook_adapter
        previous = _dpy_internals.set_webhook_adapter(adapter) if adapter is not None else None
        try:
            yield
        finally:
            _CLOCK_SCOPE.reset(token)
            if adapter is not None:
                _dpy_internals.reset_webhook_adapter(previous)

    @contextmanager
    def _bot_scope(self) -> Iterator[None]:
        token = _BOT_SCOPE.set((self, self._generation))
        adapter = self._webhook_adapter
        previous = _dpy_internals.set_webhook_adapter(adapter) if adapter is not None else None
        try:
            yield
        finally:
            _BOT_SCOPE.reset(token)
            if adapter is not None:
                _dpy_internals.reset_webhook_adapter(previous)

    def _register(self, registry: list[_C], item: _C, *, kind: str) -> Callable[[], None]:
        if not callable(item):
            raise SetupError(f"{kind} must be callable")
        registry.append(item)

        def unregister() -> None:
            try:
                registry.remove(item)
            except ValueError:
                pass

        return unregister

    def _register_pre_shutdown(self, cleanup: Callable[[], Any]) -> Callable[[], None]:
        """Register Preview-owned cleanup that runs before shutdown takes the guard."""
        return self._register(self._pre_shutdown_hooks, cleanup, kind="pre-shutdown cleanup")

    def _register_dispatch_observer(self, observer: Callable[[Any], Any]) -> Callable[[], None]:
        """Observe backend interactions immediately before gateway emission."""
        return self._register(self._dispatch_observers, observer, kind="dispatch observer")

    def _notify_dispatch_observers(self, interaction: Any) -> None:
        for observer in tuple(self._dispatch_observers):
            observer(interaction)

    async def _run_pre_shutdown(self) -> None:
        if self._pre_shutdown_complete:
            return
        task = self._pre_shutdown_task
        if task is None:

            async def drain() -> None:
                for cleanup in tuple(self._pre_shutdown_hooks):
                    result = cleanup()
                    if inspect.isawaitable(result):
                        await result
                self._pre_shutdown_hooks.clear()
                self._pre_shutdown_complete = True

            task = asyncio.create_task(drain())
            self._pre_shutdown_task = task
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise
        finally:
            if task.done() and self._pre_shutdown_task is task:
                self._pre_shutdown_task = None

    def _begin_operation(self, label: str) -> None:
        from ._diagnostics import ACTIVE_RUN

        diagnostic_run = ACTIVE_RUN.get()
        if diagnostic_run is not None:
            diagnostic_run.register(self)
        scope = _BOT_SCOPE.get()
        if scope is not None and scope[0] is self:
            raise SetupError(f"bot-owned work cannot call simcord operation {label}")
        current = _current_task()
        if self._operation_task is not None and self._operation_task is not current:
            active = self._operation_label or "another operation"
            raise SetupError(f"operation overlaps active {active}")
        if self._operation_task is None:
            self._work.reconcile(self._loop.time() if self._loop is not None else 0.0)
            self._operation_task = current
            self._operation_label = label
        self._operation_depth += 1

    def _end_operation(self) -> None:
        if self._operation_depth:
            self._operation_depth -= 1
        if not self._operation_depth:
            self._operation_task = None
            self._operation_label = None

    def _mark_mutation(self) -> None:
        if self._operation_task is not None and self._operation_task is _current_task():
            if self._preview is not None:
                self._preview._mark_action_dispatched()

    async def start(self) -> None:
        self._begin_operation("start")
        try:
            if self._started:
                raise SetupError("Env already started")
            loop = asyncio.get_running_loop()
            if loop in _LIVE_LOOPS:
                raise SetupError("Only one live Env is supported per event loop")
            _LIVE_LOOPS[loop] = self
            self._loop = loop
            self._started = True
            try:
                await _attach_bot(self, self.bot)
            except BaseException:
                await self._detach_bot()
                self._started = False
                _LIVE_LOOPS.pop(loop, None)
                raise
        finally:
            self._end_operation()

    async def restart_bot(self, bot: discord.Client | None = None) -> None:
        """Drain the old generation, detach it, and attach a fresh bot."""
        self._begin_operation("restart_bot")
        try:
            if not self._started:
                raise SetupError("Env not started; use restart_bot() only inside simcord.run()")
            await self._settle_internal()
            await self._detach_bot()
            await _attach_bot(self, bot or self.bot)
        except BaseException:
            if self._work.executors:
                # A failed drain cannot terminate a native worker or retire
                # its generation. Keep hooks installed for its descendants.
                raise
            await self._detach_bot()
            self._started = False
            if self._loop is not None and _LIVE_LOOPS.get(self._loop) is self:
                _LIVE_LOOPS.pop(self._loop, None)
            raise
        finally:
            self._end_operation()

    def _resolve_shards(self, bot: discord.Client) -> tuple[int, tuple[int, ...]]:
        requested = self.requested_shard_count
        if not isinstance(bot, discord.AutoShardedClient):
            if requested is not None:
                raise SetupError("shard_count is only valid for discord.AutoShardedClient")
            return 1, (0,)
        configured = bot.shard_count
        if configured is not None and requested is not None and configured != requested:
            raise SetupError(
                f"shard_count={requested} conflicts with the client's configured shard_count={configured}"
            )
        shard_count = configured if configured is not None else requested
        if shard_count is None:
            raise SetupError(
                "AutoShardedClient has no shard_count; pass shard_count to the client "
                "or simcord.run(bot, shard_count=...)"
            )
        if not isinstance(shard_count, int) or isinstance(shard_count, bool) or shard_count < 1:
            raise SetupError("shard_count must be a positive integer")
        shard_ids = tuple(bot.shard_ids) if bot.shard_ids is not None else tuple(range(shard_count))
        if not shard_ids:
            raise SetupError("AutoShardedClient must have at least one active shard")
        if len(set(shard_ids)) != len(shard_ids) or any(
            not isinstance(shard_id, int) or isinstance(shard_id, bool) or not 0 <= shard_id < shard_count
            for shard_id in shard_ids
        ):
            raise SetupError(f"shard_ids must be unique integers between 0 and {shard_count - 1}")
        return shard_count, shard_ids

    def _context_for_scope(
        self,
        context: contextvars.Context,
        scope: tuple[Any, int] | None,
    ) -> contextvars.Context:
        context = context.copy()
        context.run(_BOT_SCOPE.set, scope if scope is not None and scope[0] is self else None)
        return context

    def _settlement_state(self) -> _SettlementState:
        return _SettlementState(
            self._work,
            self.bot,
            self._loop,
            self._virtual_time,
            self._advancing,
            self._generation,
            self._last_dispatch,
        )

    def _schedule_timer(
        self,
        record: _CallbackRecord,
        callback: Any,
        args: tuple[Any, ...],
        schedule_context: contextvars.Context | None,
    ) -> None:
        assert self._runtime is not None
        when = record.when
        assert when is not None
        real_call_at = self._runtime.call_at
        real_monotonic = _dpy_internals.real_monotonic

        def run_real() -> None:
            if record.handle is not None and not record.handle.cancelled():
                if _wakes_recognized_wait(self._settlement_state(), record):
                    # The task suspended on a recognized wait after this
                    # timer was scheduled: the wake-up now belongs to the
                    # virtual clock alone.
                    record.real_handle = None
                    return
                # Keep recovery live if strict settlement fails before this
                # timer's instant. Reaching it retires this fallback normally.
                if when > self._virtual_time:
                    assert real_call_at is not None and real_monotonic is not None
                    record.real_handle = real_call_at(
                        real_monotonic() + max(when - self._virtual_time, 0.000001),
                        run_real,
                        context=schedule_context,
                    )
                self._request_automatic_advance(when)

        assert real_call_at is not None and real_monotonic is not None
        remaining = max(when - self._virtual_time, 0.0)
        current = _current_task()
        owned = self._work.tasks.get(current) if current is not None else None
        virtual_birth = (
            current is not None
            and owned is not None
            and owned.generation == self._generation
            and (
                (current in self._work.external_waits and _dpy_internals.is_wakeup_shaped(callback))
                or _dpy_internals.is_intentional_wait_wakeup(self.bot, callback, args, current)
            )
        )
        if not virtual_birth:
            # Wake-up timers behind a recognized wait are virtual from
            # birth — only advance_time() may ever fire them.
            record.real_handle = real_call_at(
                real_monotonic() + remaining, run_real, context=schedule_context
            )

    def _request_automatic_advance(self, when: float) -> asyncio.Task[None] | None:
        previous = self._real_advance_task
        if previous is not None:
            if not previous.done():
                if self._real_due_target is None or when > self._real_due_target:
                    # Repeated wakes at the same horizon are not new progress.
                    self._real_due_target = when
                    self._work.changed()
                return previous
            if not previous.cancelled() and previous.exception() is not None:
                return previous
        if self._advancing:
            return None

        async def advance() -> None:
            assert self._loop is not None
            try:
                await self._advance_to(max(self._virtual_time, when), self._loop.time() + self.settle_timeout)
            except TimeoutError:
                # Retain settlement failure until a public operation receives it.
                raise
            except Exception as error:
                if self._operation_task is None:
                    self._record_error(error)
                raise
            finally:
                self._real_due_target = None

        self._real_due_target = max(self._virtual_time, when)
        assert self._runtime is not None
        task = self._real_advance_task = self._runtime.create_task(advance(), context=contextvars.Context())
        # A waiting operation receives the original failure via result().
        task.add_done_callback(lambda finished: None if finished.cancelled() else finished.exception())
        return task

    async def _http_retry_delay(self, seconds: int) -> None:
        """Park SDK retries on the Env clock, independent of the transport's generation."""
        runtime = self._runtime
        if runtime is None:
            raise SetupError("HTTP retry requires a running Env")
        loop = asyncio.get_running_loop()
        waiter = loop.create_future()
        when = self._virtual_time + seconds
        record = _CallbackRecord(None, when, "Discord HTTP retry backoff")

        def wake() -> None:
            self._work.retire(record)
            if not waiter.done():
                waiter.set_result(None)

        handle = record.handle = asyncio.TimerHandle(when, wake, (), loop)
        self._work.register(record, waiter.set_result, ())
        self._work.http_retry_waits.add(waiter)

        def propagate_failure(task: asyncio.Task[None]) -> None:
            if not waiter.done():
                if task.cancelled():
                    waiter.cancel()
                elif (error := task.exception()) is not None:
                    waiter.set_exception(error)

        automatic = None
        try:
            # Login and driver calls have no test driver to progress while
            # awaiting the request. Reuse the same clock coordinator for them.
            if runtime.logging_in or _BOT_SCOPE.get() != (self, self._generation):
                while not waiter.done():
                    manual = self._advance_task
                    if manual is None or manual is self._real_advance_task:
                        break
                    if self._advance_completion is None:
                        self._advance_completion = loop.create_future()
                    await asyncio.wait(
                        (waiter, self._advance_completion), return_when=asyncio.FIRST_COMPLETED
                    )
                if not waiter.done():
                    automatic = self._request_automatic_advance(when)
                    assert automatic is not None
                    automatic.add_done_callback(propagate_failure, context=contextvars.Context())
            await waiter
        finally:
            if automatic is not None:
                automatic.remove_done_callback(propagate_failure)
            handle.cancel()
            self._work.retire(record)
            self._work.http_retry_waits.discard(waiter)

    async def shutdown(self) -> None:
        await self._run_pre_shutdown()
        self._begin_operation("shutdown")
        try:
            await self._detach_bot()
            self._started = False
            if self._loop is not None and _LIVE_LOOPS.get(self._loop) is self:
                _LIVE_LOOPS.pop(self._loop, None)
        finally:
            self._end_operation()

    async def _detach_bot(self) -> None:
        """Detach bot machinery and cancel bot-owned work only."""
        current = _current_task()
        assert self._loop is not None or not self._work.executors
        deadline = self._loop.time() + self.settle_timeout if self._loop is not None else 0.0
        if self._real_advance_task is not None and self._real_advance_task is not current:
            self._real_advance_task.cancel()
            await asyncio.gather(self._real_advance_task, return_exceptions=True)
            self._real_advance_task = None
        self._real_due_target = None
        for waiter in self._work.http_retry_waits:
            waiter.cancel()
        while True:
            to_cancel = [task for task in self._work.tasks if task is not current and not task.done()]
            for executor_record in self._work.executors.values():
                if executor_record.caller is not None:
                    executor_record.caller.cancel()
            if not to_cancel:
                if self._work.executors:
                    assert self._loop is not None
                    remaining = deadline - self._loop.time()
                    if remaining <= 0:
                        raise TimeoutError("bot did not detach; native executor work remains tracked")
                    await asyncio.wait(
                        tuple(self._work.executors),
                        timeout=remaining,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    continue
                await asyncio.sleep(0)
                if not self._work.executors and not any(
                    task is not current and not task.done() for task in self._work.tasks
                ):
                    break
                continue
            for task in to_cancel:
                task.cancel()
            await asyncio.gather(*to_cancel, return_exceptions=True)
            for task in to_cancel:
                if not task.cancelled() and (error := task.exception()) is not None:
                    self._record_error(error)
            await asyncio.sleep(0)

        if self._gateway_feed is not None:
            try:
                self.backend.subscribers.remove(self._gateway_feed)
            except ValueError:
                pass
            self._gateway_feed = None
        if isinstance(self.bot, discord.AutoShardedClient):
            _dpy_internals.clear_shards(self.bot)
        if self._adapter_token is not None:
            _dpy_internals.reset_webhook_adapter(self._adapter_token)
            self._adapter_token = None
        self._webhook_adapter = None
        for task, record in list(self._work.tasks.items()):
            if task.done():
                assert self._loop is not None
                self._work.inspect_task(task, record, self._loop, self._record_error, force=True)
        self._work.cancel_callbacks()
        _restore_loop(self)
        _dpy_internals.release_clocks(self)
        self._work.tasks.clear()
        self._work.external_waits.clear()

    async def external_wait(self, awaitable: Any, *, reason: str) -> Any:
        """Await one explicitly declared external input without blocking settlement.

        Declarations apply to the calling task, not its siblings or children.
        Framework orchestration and lifecycle tasks must declare their own
        intentional waits; unrelated unknown waits remain settlement errors.

        Wake-up timers scheduled by the declaring task while inside the wait
        are virtual: they resume only through :meth:`advance_time` or the
        awaited input itself, never the wall clock. Timers owned by other
        already-running tasks keep their normal real-time behavior.
        """
        task = _current_task()
        record = self._work.tasks.get(task) if task is not None else None
        if not isinstance(reason, str) or not reason.strip():
            message = "external_wait reason must be a non-empty string"
        elif record is None:
            message = "external_wait must run inside bot-owned work"
        elif task in self._work.external_waits:
            message = "external_wait declarations cannot be nested"
        else:
            message = None
        if message is not None:
            close = getattr(awaitable, "close", None)
            if callable(close):
                close()
            raise SetupError(message)
        assert task is not None
        self._work.external_waits[task] = reason.strip()
        try:
            return await awaitable
        finally:
            self._work.external_waits.pop(task, None)

    async def settle(
        self,
        timeout: float | None = None,  # noqa: ASYNC109
        idle: float = 0.05,
    ) -> None:
        """Join all runnable bot-owned work, leaving only recognized waits."""
        self._begin_operation("settle")
        try:
            await self._settle_internal(timeout=timeout, idle=idle)
        finally:
            self._end_operation()

    def _settle_error(self, effective: float, deadline: float) -> TimeoutError:
        state = self._settlement_state()
        pending = _owned_tasks(state)
        _virtualize_recognized_waits(state, pending)
        return TimeoutError(
            _settle_timeout_message(
                state,
                [task for task in pending if not _is_parked(state, task, deadline)],
                pending,
                effective,
                _active_callbacks(state, deadline),
            )
        )

    async def _settle_internal(
        self,
        *,
        timeout: float | None = None,  # noqa: ASYNC109
        idle: float = 0.05,
        dispatch: str | None = None,
        _deadline: float | None = None,
    ) -> None:
        effective = self.settle_timeout if timeout is None else self._validate_timeout(timeout, "timeout")
        interval = self._validate_idle(idle)
        assert self._loop is not None
        self._last_dispatch = dispatch
        deadline = self._loop.time() + effective if _deadline is None else _deadline
        stable_empty = 0
        while True:
            if self._loop.time() - self._work.reconciled_at >= interval:
                self._work.reconcile(self._loop.time())
            _run_due_virtual_callbacks(self._settlement_state(), deadline)
            before_yield = self._work.revision
            await asyncio.sleep(0)
            advancing = self._real_advance_task or self._advance_task
            if advancing is not None and advancing is not _current_task():
                done, _ = await asyncio.wait((advancing,), timeout=max(0.0, deadline - self._loop.time()))
                if not done:
                    error = self._settle_error(effective, deadline)
                    error.add_note("Timed out joining time advancement; outstanding work remains tracked.")
                    raise error
                if self._real_advance_task is advancing:
                    self._real_advance_task = None
                advancing.result()
                continue
            # Keep draining actual progress before rescanning parked SDK work.
            # A busy callback chain must still reach the deadline check below.
            if self._work.revision != before_yield and self._loop.time() < deadline:
                stable_empty = 0
                continue
            revision = self._work.revision
            state = self._settlement_state()
            pending = _owned_tasks(state)
            _virtualize_recognized_waits(state, pending)
            # Deadline facts are read only after virtualization canceled fallbacks.
            parked = [task for task in pending if _is_parked(state, task, deadline)]
            active_callbacks = _active_callbacks(state, deadline)
            # Only automatic advancement may cross blocked input, and only as
            # far as a real fallback has announced. Drain the current instant
            # before stepping so resource/timer continuations keep their order.
            horizon = self._real_due_target
            if (
                _current_task() is self._real_advance_task
                and horizon is not None
                and horizon > self._virtual_time
                and self._loop.time() < deadline
                and not active_callbacks
                and all(
                    (waiter := getattr(task, "_fut_waiter", None)) is not None and not waiter.done()
                    for task in pending
                )
            ):
                candidates = [horizon]
                for instant in (self._next_resource_deadline(), self._work.next_timer()):
                    if instant is not None:
                        candidates.append(max(self._virtual_time, instant))
                self._move_clock(min(candidates))
                stable_empty = 0
                continue
            if not self._work.executors and not active_callbacks and len(parked) == len(pending):
                stable_empty += 1
                if stable_empty >= 2:
                    return
                continue
            stable_empty = 0
            remaining = deadline - self._loop.time()
            if remaining <= 0:
                raise self._settle_error(effective, deadline)
            if any(
                record.when is not None and record.when <= self._virtual_time for record in active_callbacks
            ):
                continue
            progress = self._loop.create_future()
            self._work.progress = progress
            try:
                # Arm before checking the revision: scheduling/completion between
                # classification and arming cannot become a lost notification.
                if self._work.revision != revision:
                    continue
                await asyncio.wait(
                    (progress, *self._work.executors),
                    timeout=min(interval, remaining),
                    return_when=asyncio.FIRST_COMPLETED,
                )
            finally:
                self._work.progress = None
                progress.cancel()

    def _next_resource_deadline(self) -> float | None:
        deadlines = (
            self.backend.next_poll_deadline(),
            self.backend.next_scheduled_event_deadline(),
            self.backend.next_entitlement_deadline(),
            self.backend.next_invite_deadline(),
            self.backend.next_archive_deadline(),
        )
        return min(
            (
                self._virtual_time + max(0.0, (at - self.now()).total_seconds())
                for at in deadlines
                if at is not None
            ),
            default=None,
        )

    def _process_resource_deadlines(self) -> None:
        with self._bot_scope():
            self.backend.expire_due_polls()
            self.backend.activate_due_scheduled_events()
            self.backend.process_entitlement_deadlines()
            self.backend.expire_due_invites()
            self.backend.archive_idle_threads()

    def _move_clock(self, target: float) -> None:
        amount = max(0.0, target - self._virtual_time)
        self.backend.advance_clock(amount)
        self._process_resource_deadlines()

    async def _advance_to(self, target: float, deadline: float) -> None:
        if self._advance_task is not None:
            assert self._loop is not None
            await asyncio.wait_for(
                asyncio.shield(self._advance_task), timeout=max(0.0, deadline - self._loop.time())
            )
        self._advance_task = _current_task()
        self._advancing = True
        try:
            self._process_resource_deadlines()
            await self._settle_internal(_deadline=deadline)
            while self._virtual_time < target:
                if self._loop is not None and self._loop.time() >= deadline:
                    raise self._settle_error(self.settle_timeout, deadline)
                candidates = [target]
                for instant in (
                    self._next_resource_deadline(),
                    self._work.next_timer(),
                ):
                    if instant is not None:
                        candidates.append(max(self._virtual_time, instant))
                self._move_clock(min(candidates))
                await self._settle_internal(_deadline=deadline)
            self._process_resource_deadlines()
            await self._settle_internal(_deadline=deadline)
        finally:
            self._advancing = False
            self._advance_task = None
            if (completion := self._advance_completion) is not None:
                self._advance_completion = None
                completion.set_result(None)

    async def advance_time(self, seconds: float) -> None:
        amount = self._validate_timeout(seconds, "seconds")
        if not self._started:
            raise SetupError("Env is not running")
        self._begin_operation("advance_time")
        requested = self.now()
        try:
            assert self._loop is not None
            requested = self.now()
            requested += timedelta(seconds=amount)
            deadline = self._loop.time() + self.settle_timeout
            await self._advance_to(self._virtual_time + amount, deadline)
        except TimeoutError as error:
            error.add_note(
                f"advance_time requested {requested.isoformat()}; reached {self.now().isoformat()}; partial progress is committed"
            )
            raise
        finally:
            self._end_operation()

    @property
    def error_cursor(self) -> int:
        """Non-consuming position used by internal operation diagnostics."""
        return len(self._errors)

    def errors_since(self, cursor: int) -> tuple[BaseException, ...]:
        if isinstance(cursor, bool) or not isinstance(cursor, int) or cursor < 0:
            raise SetupError("error cursor must be a non-negative integer")
        return tuple(self._errors[cursor:])

    def _record_error(self, error: BaseException, *, unhandled: bool = True) -> None:
        identity = id(error)
        if unhandled:
            self._unhandled_error_ids.add(identity)
        if identity in self._error_ids:
            return
        self._error_ids.add(identity)
        self._errors.append(error)

    @property
    def errors(self) -> list[BaseException]:
        """Return a shallow snapshot and acknowledge only the currently captured prefix."""
        self._errors_acknowledged = self.error_cursor
        return list(self._errors)

    def _capture_errors(self) -> None:
        from discord import Client, app_commands
        from discord.ext import commands

        def observe_error(error: BaseException) -> None:
            self._record_error(error, unhandled=False)

        _dpy_internals.capture_ui_errors(self.bot, observe_error, self._record_error)

        async def on_command_error(ctx: Any, error: BaseException) -> None:
            if isinstance(error, commands.CommandNotFound):
                return
            observe_error(error)
            if not _dpy_internals.prefix_error_has_handler(self.bot, ctx):
                self._record_error(error)

        on_command_error.__simcord_error_observer__ = True
        previous_on_error = self.bot.on_error
        add_listener = getattr(self.bot, "add_listener", None)
        remove_listener = getattr(self.bot, "remove_listener", None)
        if add_listener is not None:
            previous_observer = getattr(previous_on_error, "__simcord_command_error_observer__", None)
            if previous_observer is not None and remove_listener is not None:
                remove_listener(previous_observer, "on_command_error")
            add_listener(on_command_error, "on_command_error")

        original_on_error = _dpy_internals._original_callback(previous_on_error)
        default_on_error = getattr(original_on_error, "__func__", original_on_error) is Client.on_error

        async def on_error(event_method: str, /, *args: Any, **kwargs: Any) -> None:
            import sys

            exc = sys.exc_info()[1]
            if exc is not None:
                observe_error(exc)
                if default_on_error:
                    self._record_error(exc)
            await original_on_error(event_method, *args, **kwargs)

        on_error.__simcord_original_callback__ = original_on_error
        on_error.__simcord_command_error_observer__ = on_command_error
        self.bot.on_error = on_error  # type: ignore[method-assign]
        tree = getattr(self.bot, "tree", None)
        if tree is not None:
            original = _dpy_internals._original_callback(tree.on_error)
            default_tree_error = getattr(original, "__func__", original) is app_commands.CommandTree.on_error

            async def on_tree_error(interaction: Any, error: BaseException) -> None:
                observe_error(error)
                if default_tree_error and not _dpy_internals.app_command_has_error_handler(
                    interaction.command
                ):
                    self._record_error(error)
                await original(interaction, error)

            on_tree_error.__simcord_original_callback__ = original
            tree.on_error = on_tree_error

    def preview(
        self,
        channel: ChannelHandle,
        *,
        viewers: Sequence[MemberActor | UserHandle],
        layout: Literal["message", "channel"] = "message",
        display: Literal["responsive", "fixed"] = "responsive",
        width: int = 960,
        height: int = 720,
        locale: str = "en-US",
        timezone: str = "UTC",
        presentation_time: datetime | None = None,
        assets: Mapping[str, tuple[str, bytes]] | None = None,
        sku_presentations: Mapping[str, Mapping[str, str]] | None = None,
        port: int | None = None,
    ) -> Preview:
        """Create one eagerly validated local preview context manager.

        ``layout="message"`` focuses one message; ``layout="channel"`` shows
        authorized channel history and a real actor-backed composer. ``channel``
        is the channel the session presents. ``viewers`` is a non-empty
        allowlist of same-Env handles — members for guild channels, the owning
        ``UserHandle`` for DMs. Human pages default to ``display="responsive"``,
        which fits the available workspace. ``display="fixed"`` uses an exact
        profile without shrinking. ``width``/``height`` configure that profile
        and managed-capture defaults; browser presentation changes are page-local.
        ``locale`` and ``timezone`` seed the rendered profile.
        ``assets`` maps otherwise-remote media URLs to ``(filename, bytes)``
        tuples so they render offline. ``sku_presentations`` maps positive SKU
        snowflake strings to exact ``name``/``price_text`` and a supported
        Discord ``locale``; optional ``icon_url`` values require matching
        supported raster bytes in ``assets``. No purchase state is modeled.
        ``port`` pins the loopback port.

        Returns an async context manager serving the authorized preview;
        ``preview.url`` is the capability-bearing address.
        """
        if not self._started:
            raise SetupError("Env is not running")
        if self._preview is not None and not self._preview._closed:
            raise SetupError("Only one active Preview is allowed per Env")
        self._begin_operation("preview")
        try:
            from .preview import make_preview

            return make_preview(
                self,
                channel,
                viewers=viewers,
                layout=layout,
                display=display,
                width=width,
                height=height,
                locale=locale,
                timezone=timezone,
                presentation_time=presentation_time,
                assets=assets,
                sku_presentations=sku_presentations,
                port=port,
            )
        finally:
            self._end_operation()

    # -------------------------------------------------------------- builders

    def create_user(
        self,
        name: str,
        *,
        id: int | None = None,
        created_at: datetime | None = None,
        bot: bool = False,
        system: bool = False,
        global_name: str | None = None,
        discriminator: str = "0",
        public_flags: discord.PublicUserFlags | None = None,
        avatar: str | None = None,
        locale: str | discord.Locale = "en-US",
    ) -> UserHandle:
        """Create a virtual user.

        Pass ``id`` to pin an exact snowflake or ``created_at`` (aware UTC datetime)
        to set ``user.created_at`` for account-age checks (mutually exclusive).
        ``bot=True`` makes messages this user posts arrive with
        ``message.author.bot`` set — the way a bot/application account, or a
        webhook (see :meth:`GuildHandle.create_webhook`), appears to the bot
        under test. ``system=True`` marks an official Discord system account.
        ``global_name`` is the display name (distinct from the unique
        ``name``/username); ``discriminator`` is the legacy four-digit tag
        (``"0"`` for migrated accounts); ``public_flags`` carries badge flags
        such as ``verified_bot``; ``avatar`` is the avatar image hash
        (``None`` falls back to a default avatar); ``locale`` sets the user's
        Discord client locale reported on ``interaction.locale``.
        """
        normalized_locale = _normalize_locale(locale)
        return UserHandle(
            self,
            self.backend.make_user(
                name,
                id=id,
                created_at=created_at,
                bot=bot,
                system=system,
                global_name=global_name,
                discriminator=discriminator,
                public_flags=public_flags.value if public_flags is not None else 0,
                avatar=avatar,
                locale=normalized_locale,
            ),
        )

    def create_sku(
        self,
        name: str,
        *,
        type: discord.SKUType = discord.SKUType.subscription,
        flags: discord.SKUFlags | None = None,
        id: int | None = None,
        slug: str | None = None,
    ) -> SKUHandle:
        """Arrange an explicit catalog SKU, including non-grantable subscription groups."""
        if not isinstance(type, discord.SKUType):
            raise SetupError("type must be a discord.SKUType")
        if flags is not None and not isinstance(flags, discord.SKUFlags):
            raise SetupError("flags must be discord.SKUFlags")
        if flags is None:
            flags = (
                discord.SKUFlags(guild_subscription=True)
                if type in (discord.SKUType.subscription, discord.SKUType.subscription_group)
                else discord.SKUFlags(available=True)
            )
        sku = self.backend.create_sku(name, type=type.value, flags=flags.value, id=id, slug=slug)
        return SKUHandle(self, sku.id)

    def seed_subscription(
        self,
        sku: SKUHandle | int,
        user: UserHandle | MemberActor | int,
        *,
        guild: GuildHandle | int | None = None,
        period: timedelta = timedelta(days=30),
        status: int = 0,
        renewal_sku_ids: Sequence[SKUHandle | int] | None = None,
        canceled_at: datetime | None = None,
        current_period_start: datetime | None = None,
        current_period_end: datetime | None = None,
        country: str | None = None,
        id: int | None = None,
        entitlement_type: int = 1,
    ) -> SubscriptionHandle:
        """Arrange a subscription and its entitlement without events, including before startup."""
        from .actors import MemberActor

        sub = self.backend.create_subscription(
            _fixture_id(self, sku, SKUHandle, "sku"),
            _fixture_id(self, user, (UserHandle, MemberActor), "user"),
            guild_id=_fixture_id(self, guild, GuildHandle, "guild") if guild is not None else None,
            live=False,
            period=period,
            status=status,
            renewal_sku_ids=_sku_ids(self, renewal_sku_ids) if renewal_sku_ids is not None else None,
            canceled_at=canceled_at,
            current_period_start=current_period_start,
            current_period_end=current_period_end,
            country=country,
            id=id,
            entitlement_type=entitlement_type,
        )
        return SubscriptionHandle(self, sub.id)

    async def create_subscription(
        self,
        sku: SKUHandle | int,
        user: UserHandle | MemberActor | int,
        *,
        guild: GuildHandle | int | None = None,
        period: timedelta = timedelta(days=30),
        start_inactive: bool = False,
        country: str | None = None,
        id: int | None = None,
        entitlement_type: int = 1,
    ) -> SubscriptionHandle:
        """Buy a subscription for a user, or for ``guild`` with ``user`` as the buyer.

        Emits an inactive CREATE, the entitlement CREATE, then an active UPDATE.
        ``start_inactive=True`` stops after the first event until ``activate()``.
        """
        from .actors import MemberActor

        self._begin_operation("create_subscription")
        try:
            if not self._started:
                raise SetupError("create_subscription requires a running Env")
            if not isinstance(start_inactive, bool):
                raise SetupError("start_inactive must be a boolean")
            sub = self.backend.create_subscription(
                _fixture_id(self, sku, SKUHandle, "sku"),
                _fixture_id(self, user, (UserHandle, MemberActor), "user"),
                guild_id=_fixture_id(self, guild, GuildHandle, "guild") if guild is not None else None,
                live=True,
                period=period,
                status=1,
                renewal_sku_ids=None,
                country=country,
                id=id,
                entitlement_type=entitlement_type,
            )
            if not start_inactive:
                self.backend.activate_subscription(sub.id)
            self._mark_mutation()
            try:
                await self._settle_internal(dispatch="SUBSCRIPTION_CREATE")
            except BaseException as error:
                error.add_note(f"Subscription {sub.id} was committed. Do not retry creation.")
                raise
            return SubscriptionHandle(self, sub.id)
        finally:
            self._end_operation()

    def seed_entitlement(
        self,
        sku: SKUHandle | int,
        *,
        user: UserHandle | MemberActor | int | None = None,
        guild: GuildHandle | int | None = None,
        type: discord.EntitlementType | None = None,
        id: int | None = None,
        starts_at: datetime | None = None,
        ends_at: datetime | None = None,
        deleted: bool = False,
        consumed: bool = False,
        scheduled_end_at: datetime | None = None,
    ) -> EntitlementHandle:
        """Arrange historical state without emitting CREATE, including before startup."""
        from .actors import MemberActor

        if type is not None and not isinstance(type, discord.EntitlementType):
            raise SetupError("type must be a discord.EntitlementType")
        entitlement = self.backend.seed_entitlement(
            _fixture_id(self, sku, SKUHandle, "sku"),
            user_id=_fixture_id(self, user, (UserHandle, MemberActor), "user") if user is not None else None,
            guild_id=_fixture_id(self, guild, GuildHandle, "guild") if guild is not None else None,
            type=type.value if type is not None else None,
            id=id,
            starts_at=starts_at,
            ends_at=ends_at,
            deleted=deleted,
            consumed=consumed,
            scheduled_end_at=scheduled_end_at,
        )
        return EntitlementHandle(self, entitlement.id)

    async def grant_entitlement(
        self,
        sku: SKUHandle | int,
        *,
        user: UserHandle | MemberActor | int | None = None,
        guild: GuildHandle | int | None = None,
        type: discord.EntitlementType | None = None,
        id: int | None = None,
        starts_at: datetime | None = None,
        scheduled_end_at: datetime | None = None,
    ) -> EntitlementHandle:
        """Commit a live grant, emit CREATE and settle. Failures do not roll it back."""
        from .actors import MemberActor

        self._begin_operation("grant_entitlement")
        try:
            if not self._started:
                raise SetupError("grant_entitlement requires a running Env")
            if type is not None and not isinstance(type, discord.EntitlementType):
                raise SetupError("type must be a discord.EntitlementType")
            entitlement = self.backend.grant_entitlement(
                _fixture_id(self, sku, SKUHandle, "sku"),
                user_id=_fixture_id(self, user, (UserHandle, MemberActor), "user")
                if user is not None
                else None,
                guild_id=_fixture_id(self, guild, GuildHandle, "guild") if guild is not None else None,
                type=type.value if type is not None else None,
                id=id,
                starts_at=starts_at,
                scheduled_end_at=scheduled_end_at,
            )
            self._mark_mutation()
            try:
                await self._settle_internal(dispatch="ENTITLEMENT_CREATE")
            except BaseException as error:
                error.add_note(
                    f"Entitlement {entitlement.id} was committed; recover with env.get_entitlement({entitlement.id}). Do not retry the grant."
                )
                raise
            return EntitlementHandle(self, entitlement.id)
        finally:
            self._end_operation()

    def get_entitlement(self, entitlement_id: int) -> EntitlementHandle:
        """Recover fixture authority by ID, including after a committed grant times out."""
        entitlement_id = _fixture_id(self, entitlement_id, EntitlementHandle, "entitlement")
        self.backend.get_entitlement(entitlement_id)
        return EntitlementHandle(self, entitlement_id)

    def get_subscription(self, subscription_id: int) -> SubscriptionHandle:
        """Recover a subscription's handle by ID, including after a committed purchase times out."""
        subscription_id = _fixture_id(self, subscription_id, SubscriptionHandle, "subscription")
        if subscription_id not in self.backend.subscriptions:
            raise SetupError(f"no subscription with id {subscription_id}")
        return SubscriptionHandle(self, subscription_id)

    def create_guild(
        self,
        name: str = "Test Guild",
        *,
        id: int | None = None,
        created_at: datetime | None = None,
        shard_id: int | None = None,
        owner: UserHandle | None = None,
        description: str | None = None,
        verification_level: discord.VerificationLevel | None = None,
        notifications: discord.NotificationLevel | None = None,
        content_filter: discord.ContentFilter | None = None,
        preferred_locale: str | discord.Locale | None = None,
        afk_timeout: int | None = None,
        unavailable: bool = False,
        allow_requests: bool = False,
    ) -> GuildHandle:
        """Create a guild.

        Pass ``id`` to pin a known id — e.g. to match a bot that syncs its
        commands to a hardcoded guild id, so ``strict_sync`` can stay on.
        Pass an aware ``created_at`` datetime to generate a snowflake encoding
        that creation timestamp (mutually exclusive with ``id``).
        ``shard_id`` creates a snowflake owned by that shard; when both are
        provided they must agree. Pass ``owner`` to make a specific user the
        guild owner (owners bypass every permission check); by default a fresh
        synthetic owner is created so the bot never owns the guild. To start
        with a guild already in outage, pass ``unavailable=True`` before
        starting the Env. Also pass ``allow_requests=True`` to keep guild-owned
        HTTP requests routed normally during that outage, subject to injected
        faults. This is a test choice, not documented Discord behavior. Use
        ``await guild.set_unavailable()`` once the Env is running.

        The remaining keywords seed settings that the bot can read back off
        ``discord.Guild`` and later change via ``Guild.edit`` (the keyword
        names here are friendlier aliases, such as ``notifications`` for
        ``default_notifications``).
        """
        if not isinstance(unavailable, bool):
            raise SetupError("unavailable must be a boolean")
        if not isinstance(allow_requests, bool):
            raise SetupError("allow_requests must be a boolean")
        if allow_requests and not unavailable:
            raise SetupError("allow_requests=True requires unavailable=True")
        if unavailable and self._started:
            raise SetupError("Create the guild first, then await guild.set_unavailable() in a running Env")
        if shard_id is not None:
            if (
                not isinstance(shard_id, int)
                or isinstance(shard_id, bool)
                or not 0 <= shard_id < self._shard_count
            ):
                raise ValueError(f"shard_id must be between 0 and {self._shard_count - 1}")
            if id is not None and (id >> 22) % self._shard_count != shard_id:
                raise ValueError(f"id {id} does not belong to shard {shard_id}")
        settings: dict[str, Any] = {}
        if description is not None:
            settings["description"] = description
        if verification_level is not None:
            settings["verification_level"] = verification_level.value
        if notifications is not None:
            settings["default_message_notifications"] = notifications.value
        if content_filter is not None:
            settings["explicit_content_filter"] = content_filter.value
        if preferred_locale is not None:
            settings["preferred_locale"] = _normalize_locale(preferred_locale)
        if afk_timeout is not None:
            settings["afk_timeout"] = afk_timeout
        handle = GuildHandle(
            self,
            self.backend.create_guild(
                name,
                id=id,
                created_at=created_at,
                owner_id=owner.id if owner is not None else None,
                shard_id=shard_id,
                shard_count=self._shard_count,
                unavailable=unavailable,
                allow_outage_requests=allow_requests,
                **settings,
            ),
        )
        self._guilds.append(handle)
        return handle

    @property
    def guild(self) -> GuildHandle:
        """The first created guild, for the common single-guild case."""
        if not self._guilds:
            raise SetupError("No guild created yet; call env.create_guild() first")
        return self._guilds[0]

    # ----------------------------------------------------------- diagnostics

    def explain_permissions(self, actor: Any, channel: Any) -> dict[str, Any]:
        """Show how a member's permissions in a channel are worked out.

        ``actor`` and ``channel`` accept handles, discord.py objects or IDs.
        The result has ``actor_id``, ``guild_id``, ``channel_id``,
        ``permission_channel_id`` (the parent, for a thread), ``effective``
        (the final bits) and ``steps``. Each step has ``source``, ``before``,
        ``allow``, ``deny`` and ``after``, where
        ``after = (before & ~deny) | allow``. It explains permission bits only,
        not role hierarchy or the rules of a particular request.
        """
        from .backend import permissions

        actor_id = actor if isinstance(actor, int) else actor.id
        channel_id = channel if isinstance(channel, int) else channel.id
        stored = self.backend.get_channel(channel_id)
        if stored.guild_id is None:
            raise SetupError("explain_permissions requires a guild channel")
        permission_channel = self.backend.get_channel(stored.permission_channel_id())
        self.backend.compute_permissions(stored.guild_id, actor_id, channel_id)
        result = permissions.explain(
            self.backend.get_guild(stored.guild_id), actor_id, permission_channel, now=self.now()
        )
        result["channel_id"] = channel_id
        result["permission_channel_id"] = permission_channel.id
        return result

    @property
    def permission_checks(self) -> list[dict[str, Any]]:
        """Bot-only checks: IDs, required/missing names, effective bits, allowed, reason/code."""
        return copy.deepcopy(self.backend.permission_checks)

    def observed_permissions(self) -> discord.Permissions:
        """Union of bot-required flags, including checks that were denied."""
        from .backend.permissions import flag

        value = 0
        for record in self.backend.permission_checks:
            for name in record["required"]:
                value |= flag(name)
        return discord.Permissions(value)

    @property
    def degradations(self) -> list[dict[str, Any]]:
        """JSON-friendly fidelity fallbacks, each with ``kind`` and operation detail."""
        return copy.deepcopy(self.backend.degradations)

    def assert_no_degradations(self) -> None:
        """Explicitly fail on recorded fidelity fallbacks; ordinary teardown does not."""
        if self.backend.degradations:
            raise AssertionError(f"simcord degradations: {self.backend.degradations!r}")

    @property
    def http_requests(self) -> list[HttpLogEntry]:
        """Every REST call the bot made as a structured request record."""
        return self.backend.http_requests

    def transcript(self) -> str:
        """Human-readable record of everything that happened, in order.

        One line per gateway event injected and REST call the bot made — the
        "what did the bot actually do" dump, including events DROPPED (missing
        intent, visibility or availability) or CENSORED (missing message_content).
        The pytest plugin attaches this to failing tests automatically.
        """
        lines = []
        for kind, name, payload in self.backend.transcript:
            detail = repr(payload) if kind == "DENIAL" else _summarize(payload)
            lines.append(f"{kind:<8} {name:<28} {detail}")
        return "\n".join(lines)

    def raise_errors(self) -> None:
        """Re-raise everything the bot raised during the test, as a group.

        Exceptions from command handlers, app-command callbacks and event
        listeners are captured into :attr:`errors` rather than propagating into
        your test (that is what lets a bot keep running after one handler
        fails). Call this to assert the bot ran cleanly: it raises an
        ``ExceptionGroup`` of everything captured — even a single error — and
        does nothing if there were none.
        This acknowledges only the current prefix, so errors captured later
        still fail teardown.
        """
        self._raise_errors_since(0)

    def _raise_errors_since(self, cursor: int) -> None:
        captured = self.errors_since(cursor)
        self._errors_acknowledged = self.error_cursor
        if not captured:
            return
        message = f"bot raised {len(captured)} error(s) during the test"
        if all(isinstance(exc, Exception) for exc in captured):
            raise ExceptionGroup(message, captured)  # type: ignore[arg-type]
        raise BaseExceptionGroup(message, captured)

    def inject_error(
        self,
        method: str,
        path: str,
        *,
        status: int = 500,
        code: int = 0,
        message: str = "Internal Server Error (injected by test)",
        times: int | None = 1,
        guild: GuildHandle | int | None = None,
    ) -> None:
        """Inject failures into matching REST or webhook request attempts.

        ``path`` is an fnmatch pattern against the API path, e.g.
        ``"/channels/*/messages"``; ``method`` may be ``"*"``. Pass ``guild``
        to match only supported routes belonging to that guild (by handle or
        ID), including during an outage. Each retry consumes one attempt.
        ``times=None`` keeps the fault active until cleared with
        :meth:`clear_injected_errors` or the test ends.
        """
        self.backend.faults.append(
            {
                "method": method,
                "path": path,
                "status": status,
                "code": code,
                "message": message,
                "times": times,
                "guild_id": _fixture_id(self, guild, GuildHandle, "guild") if guild is not None else None,
            }
        )

    def clear_injected_errors(self, *, guild: GuildHandle | int | None = None) -> None:
        """Remove all injected HTTP faults, or only those scoped to ``guild``."""
        faults = self.backend.faults
        if guild is None:
            faults.clear()
        else:
            guild_id = _fixture_id(self, guild, GuildHandle, "guild")
            faults[:] = [fault for fault in faults if fault["guild_id"] != guild_id]


def _guard_env_sync(method: Any) -> Any:
    @wraps(method)
    def guarded(self: Env, *args: Any, **kwargs: Any) -> Any:
        self._begin_operation(method.__name__)
        try:
            return method(self, *args, **kwargs)
        finally:
            self._end_operation()

    return guarded


Env.create_user = _guard_env_sync(Env.create_user)  # type: ignore[method-assign]
Env.create_guild = _guard_env_sync(Env.create_guild)  # type: ignore[method-assign]
Env.create_sku = _guard_env_sync(Env.create_sku)  # type: ignore[method-assign]
Env.seed_subscription = _guard_env_sync(Env.seed_subscription)  # type: ignore[method-assign]
Env.seed_entitlement = _guard_env_sync(Env.seed_entitlement)  # type: ignore[method-assign]
Env.inject_error = _guard_env_sync(Env.inject_error)  # type: ignore[method-assign]
Env.clear_injected_errors = _guard_env_sync(Env.clear_injected_errors)  # type: ignore[method-assign]


def _summarize(payload: Any, limit: int = 140) -> str:
    """One-line gist of a payload: author/content for messages, else trimmed repr."""
    if not isinstance(payload, dict):
        return "" if payload is None else repr(payload)[:limit]
    parts = []
    author = payload.get("author")
    if isinstance(author, dict) and author.get("username"):
        parts.append(f"author={author['username']}")
    for key in ("content", "name", "custom_id", "user_id", "channel_id"):
        if payload.get(key):
            parts.append(f"{key}={payload[key]!r}")
    data = payload.get("data")
    if isinstance(data, dict) and data.get("name"):
        parts.append(f"command={data['name']!r}")
    text = " ".join(parts) or repr(payload)
    return text[:limit]


class run:
    """Start a bot in a simulated Discord: ``async with simcord.run(bot) as env:``.

    The bot logs in and receives READY before the block runs. Keyword
    arguments are the ``Env`` options. On exit the bot shuts down, and errors
    the test didn't check are raised as an ``ExceptionGroup``. Reading
    ``env.errors`` checks the errors captured so far. Pass
    ``check_errors=False`` to skip this.
    """

    def __init__(self, bot: discord.Client, **options: Any) -> None:
        self._env = Env(bot, **options)

    async def __aenter__(self) -> Env:
        await self._env.start()
        self._clock_context = self._env.time_context()
        self._clock_context.__enter__()
        return self._env

    async def __aexit__(self, exc_type: Any, *exc_info: Any) -> None:
        env = self._env
        try:
            await env.shutdown()
        finally:
            self._clock_context.__exit__(exc_type, *exc_info)
        # Don't mask an exception already propagating out of the test body.
        if exc_type is None and env.check_errors:
            env._raise_errors_since(env._errors_acknowledged)
