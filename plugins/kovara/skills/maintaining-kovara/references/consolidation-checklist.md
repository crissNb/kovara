# Consolidation & Taxonomy Checklist

Use during periodic vault hygiene when the directory tree grows large.

## Before Moving, Merging, or Reverting
- Always use `kovara-cli mv <src> <dst>` instead of raw `mv` so incoming links, outgoing relative links inside the moved file, and `votes.jsonl` history rewrite automatically.
- Before merging two notes, check `kovara-cli relations <note>` on both so no backlinks are lost.
- Before deleting any note (`kovara-cli rm`), confirm explicitly with the human user.
- If the vault has git history enabled (`kovara-cli info`), inspect past revisions via `kovara-cli git history <path> --patch` and recover bad edits safely with `kovara-cli git restore <rev> <path>`.

## Healthy Taxonomy Signals
- Each directory holds a coherent conceptual cluster (typically 2–15 notes); split when a directory grows sprawling and noisy.
- Top-level directories stay clean and semantic rather than mirroring random repo checkout paths.
- Timeless user preferences are marked `scope: global` and `pinned: true`.
- No note mixes global personal preferences with repo-specific deploy commands—split those into separate `global` and `project` notes linked with `related`.
- Every note contains *why* a rule or decision exists, not just a bare command snippet.
