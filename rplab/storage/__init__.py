"""SQLite storage, the prompt registry and traces, timeline rollback helpers.

Import a submodule by name (``from rplab.storage import prompts``). The package itself imports none of
them: the prompt registry is read from the lowest layers (domains, epistemic), and the timeline depends
on the pipeline, so an eager import here would tie those layers in a cycle.
"""

__all__ = ["db", "prompts", "timeline"]
