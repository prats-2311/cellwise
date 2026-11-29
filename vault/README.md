# Cellwise Smell Pack

This directory is a Relate markdown vault holding Cellwise's spreadsheet smell checks and the research papers behind them.

## Labels
- `:Smell` (`vault/Smell/*.md`): named, documented Cypher queries run by `cellwise risks`
- `:Research` (`vault/Research/*.md`): papers cited via `[:CITES]`
- `:Vault` (`vault/README.md`): vault overview

## Open in Relate
```sh
relate --snapshot-format markdown --markdown-body-properties text --database vault
```

Example query:
```cypher
MATCH (s:Smell)-[:CITES]->(r:Research) RETURN s.title, r.title, r.year
```

Opening the vault in place writes Relate runtime files (`vault/.relate/`, `vault/log.md`, `vault/**/index.md`), which are gitignored.
