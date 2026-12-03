'''Trusted entry points: the few skill helpers that must reach files the scope does not cover.

Agent code is judged against the conversation's scope on every file it opens. A skill helper runs
inside that same call, so it is judged too, and that is right for nearly all of them: they read
skill files and write to the path they are given. `sop_search` is the exception. It queries the
shared SOP index (a Chroma database and a BM25 corpus under `persistence/memory`), which is neither
the conversation's file nor a skill, and Chroma opens SQLite natively and from worker threads.

Widening the scope to that folder would let the agent read and write the index with `pandas` and
`open`. Instead the one function is offered to the agent in a wrapped form that runs with the
check suspended. The agent cannot reach the suspending code: it exists only as the closure inside
the wrapper, and the wrapper is handed out by the interpreter's attribute hook, so what the agent
holds is the guarded callable and nothing it could use to run its own code unchecked.

What keeps this narrow:

* Only functions named in `TRUSTED_ENTRY_POINTS` are wrapped, matched by the module they are
  copied from and their name.
* Each takes plain values (a query string and numbers), never a path.
* The arguments are checked to be plain values before the check is suspended.
'''

from __future__ import annotations

import functools

from backend.utils import scope_native
from backend.utils.scope_policy import _active

# (module the agent imports it from, function name) -> argument types the function accepts.
TRUSTED_ENTRY_POINTS = {
    ('scripts.sop_search', 'sop_search'): (str, int, float, bool, type(None)),
}

_cache = {}


def _plain(value, allowed):
    '''Say whether an argument is one of the plain types a trusted function takes.'''

    return isinstance(value, allowed)


def _trusted(module_name, name, function, allowed):
    '''Wrap one function so it runs with the scope check suspended.

    Parameters:
    ---------
    module_name (str): the module it was copied from, for the message.
    name (str): the function's name.
    function (callable): the real function.
    allowed (tuple): the argument types it accepts.

    Returns:
    ----------
    wrapper (callable): refuses an argument that is not a plain value, then runs `function` unchecked.
    '''

    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        for value in (*args, *kwargs.values()):
            if not _plain(value, allowed):
                raise TypeError(f'{module_name}.{name} takes plain values only, got {type(value).__name__}.')
        token = _active.set(None)
        try:
            return function(*args, **kwargs)
        finally:
            _active.reset(token)

    return wrapper


def wrap_attribute(module_name, attribute_name, value):
    '''Offer the agent the right version of an attribute of a module it imports.

    Called by the interpreter for each attribute it copies into an imported module. A trusted entry
    point comes back wrapped; a native file reader or writer comes back guarded
    (`scope_native`); anything else is unchanged.

    Parameters:
    ---------
    module_name (str): the module the attribute is being copied from.
    attribute_name (str): its name.
    value (any): the attribute.

    Returns:
    ----------
    result (any): the stand-in, or `value` unchanged.
    '''

    key = (module_name, attribute_name)
    if key in TRUSTED_ENTRY_POINTS and callable(value):
        cached = _cache.get(id(value))
        if cached is not None:
            return cached[1]
        wrapped = _trusted(module_name, attribute_name, value, TRUSTED_ENTRY_POINTS[key])
        # Kept with the original so its id cannot be reused while the entry lives
        _cache[id(value)] = (value, wrapped)
        return wrapped
    return scope_native.wrap_attribute(module_name, attribute_name, value)


__all__ = ['TRUSTED_ENTRY_POINTS', 'wrap_attribute']
