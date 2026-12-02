# Source and data sharing boundary

This tree contains source, method specifications, public software taxonomies,
synthetic fixtures, and documentation. Provider credentials, private server
inventories, real browser/mail profiles, and production rollout logs are excluded.

Adapters may read document contents, browser state, and email metadata from your
environment. Snapshots, prompts, manifests, and logs may contain that content or
user-supplied paths. Audit generated run bundles separately before sharing.

Ignored locations include outputs, trajectories, generated evolution trees,
authentication directories, `.env` files, and virtual environments. Ignore rules
do not remove already tracked files and do not replace a release review.

Examples under `samples/` and `tests/fixtures/` are synthetic. Public dependency
and software-documentation links identify upstream resources.
