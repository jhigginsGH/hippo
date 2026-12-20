# Hippo 0.1.1

A fix release: hub parents now stay at the most specific hub. Nothing to do by hand; `/hippo-update` installs it.

## Fixed

- When a node sits under a sub-hub, `/hippo-ingest` and `/hippo-link` now give it only the sub-hub as its parent, not the hubs above it as well. The node still shows under those hubs in `hippo tree`, through the sub-hub. When they propose a parent or a new hub, they now show which broader hub each node would drop, before you approve. `MANUAL.md` and `GLOSSARY.md` describe the same rule. Nodes already filed keep their current parents until a new parent or hub replaces them, or you remove the broader hub by hand.
