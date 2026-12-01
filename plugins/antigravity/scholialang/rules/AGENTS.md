# Scholialang Tracing Guidelines

When a Scholialang session trace DAG is active in this workspace:

- Append concise, user-facing atoms at meaningful boundaries with `scholia_dag_add_atom` using the active `dag_id`: `Observation` for notable file/command/query results, `Deciding` at branch points, `Finding` for conclusions, `Action` for durable external changes, and `Contradiction` or `Retract` when prior conclusions are invalidated.
- Link new atoms to prior atoms via `links` (`derived_from`, `supports`, `refutes`, `depends_on`).
- Append a `Concluding` atom linked to the session `Goal` when closing out a task or milestone.
- Never record secrets, credentials, private keys, raw customer data, or hidden chain-of-thought. Prefer short summaries and file path references over pasting large file contents.
- Prefer `scholia_dag_summary`, `scholia_dag_frontier`, `scholia_dag_neighbors`, and `scholia_dag_search` before reading full DAG content with `scholia_dag_read`.
- Respect opt-outs: if `SCHOLIA_AUTOEMIT=0` or a `.scholia-off` file is present in the project root, do not auto-emit unless the user explicitly asks to trace.
