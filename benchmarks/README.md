# Benchmarks

Benchmarks run agrag on public datasets and write a run record with a trace. A run from a clean worktree with complete usage goes under `benchmarks/results/` for commit. Other completed runs go under the ignored `reports/benchmarks/` directory. Full runs with complete usage upload their trace to the configured Hugging Face dataset repository. Lite runs keep the trace beside the record.

```bash
make bench-dry DOMAIN=<name> MODE=lite   # bound the calls and tokens, no model
make bench-lite DOMAIN=<name>            # run the lite set
make bench DOMAIN=<name>                 # run the full set, asks first
make bench-extraction EXTRACTOR=llm      # score the labeled extraction set
make bench-planted REPEATS=1             # compare runs with and without a planted decision
uv run python -m benchmarks report       # print the committed records
```

Each record names the dataset and its revision, the model of each role, and the commit. An extraction record holds precision, recall, F1 and example count for each entity type.

A planted-error record compares runs that can see a wrong earlier decision with runs that cannot. Each run records the id of the planted decision and whether the agent read it. The run checks its estimated calls and tokens against the financial lite cap before it starts any service or model call. Pass `--max-llm-calls` and `--max-tokens` to `python -m benchmarks planted-error` when a selected subset needs a different bound.
