# Cellwise Smell Pack

This directory is a Relate markdown vault holding Cellwise's spreadsheet smell checks, research papers, and audited corpus findings.

## Labels
- `:Smell` (`vault/Smell/*.md`): named, documented Cypher queries run by `cellwise risks`
- `:Research` (`vault/Research/*.md`): papers cited via `[:CITES]`
- `:Finding` (`vault/Finding/*.md`): rare findings written by `cellwise audit --write-vault`
- `:Workbook` (`vault/Workbook/*.md`): audited workbooks linked from findings
- `:Vault` (`vault/README.md`): vault overview

## Open in Relate
```sh
relate --snapshot-format markdown --markdown-body-properties text --database vault
```

Example queries:
```cypher
MATCH (s:Smell)-[:CITES]->(r:Research) RETURN s.title, r.title, r.year
MATCH (f:Finding)-[:FOUND_BY]->(s:Smell) RETURN s.title, f.review, count(f)
```

Opening the vault in place writes Relate runtime files (`vault/.relate/`, `vault/log.md`, `vault/**/index.md`), which are gitignored.
