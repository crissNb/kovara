# Consolidation & Taxonomy Checklist

Use during periodic vault hygiene when the directory tree grows large.

## Before Moving or Merging
- Always use `kovara-cli mv <src> <dst>` instead of raw `mv` so incoming frontmatter `relations` and inline `[[wikilinks]]` rewrite automatically.
- Before merging two notes, check `kovara-cli relations <note>` on both so no backlinks are lost.
- Before deleting any note (`kovara-cli rm`), confirm explicitly with the human user.

## Healthy Taxonomy Signals
- Each directory holds a coherent conceptual cluster (typically 2–15 notes); split when a directory grows sprawling and noisy.
- Top-level directories stay clean and semantic rather than mirroring random repo checkout paths.
- User preferences are easy to spot and marked `scope: global`.
- No note mixes global personal preferences with repo-specific secrets or deploy commands—split those into separate `global` and `project` notes linked with `related`.
- Every note contains *why* a rule or decision exists, not just a bare command snippet.
