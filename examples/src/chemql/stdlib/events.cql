// events — In-process event bus: publish named events and subscribe with handlers.
// Requires lambda support (fn{...}). (ChemQL standard library)

[[[
import threading as _ev_threading

_EV_HANDLERS = {}
_EV_LOG = []
_EV_LOCK = _ev_threading.Lock()

def _ev_subscribe(event, handler):
    if not callable(handler):
        raise ValueError("handler must be a function.")
    with _EV_LOCK:
        _EV_HANDLERS.setdefault(str(event), []).append(handler)

def _ev_unsubscribe(event, handler=None):
    with _EV_LOCK:
        key = str(event)
        if handler is None:
            _EV_HANDLERS.pop(key, None)
        elif key in _EV_HANDLERS:
            _EV_HANDLERS[key] = [h for h in _EV_HANDLERS[key] if h is not handler]

def _ev_publish(event, data=None):
    key = str(event)
    with _EV_LOCK:
        handlers = list(_EV_HANDLERS.get(key, []))
        _EV_LOG.append({"event": key, "data": data})
    errors = []
    for handler in handlers:
        try:
            handler(data)
        except Exception as exc:
            errors.append(str(exc))
    return {"delivered": len(handlers), "errors": errors}

def _ev_publish_many(events):
    results = []
    for event in events:
        if not isinstance(event, (list, tuple)) or len(event) not in (1, 2):
            raise ValueError("Each event must be [name] or [name, data].")
        results.append(_ev_publish(event[0], event[1] if len(event) == 2 else None))
    return results

def _ev_once(event, handler):
    if not callable(handler):
        raise ValueError("handler must be a function.")
    def wrapper(data, _h=handler, _e=event):
        _ev_unsubscribe(_e, wrapper)
        _h(data)
    _ev_subscribe(event, wrapper)

def _ev_log(limit=100):
    with _EV_LOCK:
        return list(_EV_LOG[-int(limit):])

def _ev_clear_log():
    with _EV_LOCK:
        _EV_LOG.clear()

def _ev_subscribers(event):
    with _EV_LOCK:
        return len(_EV_HANDLERS.get(str(event), []))

def _ev_reset():
    with _EV_LOCK:
        _EV_HANDLERS.clear()
        _EV_LOG.clear()
]]]

public func subscribe{event, handler}
    _ev_subscribe(event, handler)
    return handler
endfunc

public func unsubscribe{event, handler?}
    _ev_unsubscribe(event, handler)
    return None
endfunc

public func once{event, handler}
    _ev_once(event, handler)
    return handler
endfunc

public func publish{event, data?}
    return _ev_publish(event, data)
endfunc

public func publish_many{events}
    return _ev_publish_many(events)
endfunc

public func log{limit=100}
    return _ev_log(limit)
endfunc

public func clear_log{}
    _ev_clear_log()
    return None
endfunc

public func subscribers{event}
    return _ev_subscribers(event)
endfunc

public func reset{}
    _ev_reset()
    return None
endfunc
