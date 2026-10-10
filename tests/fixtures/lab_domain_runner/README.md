# Synthetic runner fixtures

All executable fixtures are built in `tests/test_lab_domain_runner.py` and
`tests/test_lab_domain_source.py`, with explicit `synthetic_fixture` provenance.
They use fabricated UID chains, numeric matrices and locally pinned current code.
No fixture is derived from live, holdout, test, attestation or snapshot records.

The fixture catalogue uses symbolic role names. It is deliberately inadmissible
as a reviewed catalogue for an actual source. Real query strings, units,
aggregation and source references require operator review and an independently
hashed registration before a future collection.
