"""Adapters: the concrete things that plug into the ports (a provider, a tracer).

An adapter sees ``aisdk.contract``, ``aisdk.ports`` and the pure helpers of ``aisdk.core.cache``. The core never imports
an adapter: the registry finds one by name when a configuration asks for it. Each adapter that needs a third-party
package says so (``aisdk[otel]``); the Anthropic adapter needs none.
"""
