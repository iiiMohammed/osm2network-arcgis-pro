# Product

What this toolbox is for, and how to choose when an issue or a pull request does not say. How to install and use it is in
the [README](README.md).

## The problem

OpenStreetMap has the streets, but not in a form that ArcGIS Network Analyst can route on. Access tags, one-way streets,
turn restrictions and speeds have to become a network dataset first, and be brought up to date when the map changes.

## Who it is for

- GIS analysts who have ArcGIS Pro and Network Analyst and need routes, service areas or travel times in their own area.
- Administrators who publish that network as a routing service on ArcGIS Enterprise.
- Contributors who know OpenStreetMap tagging. Most of the code runs and is tested without ArcGIS.

## What it is not

- Not a routing engine. Network Analyst solves the routes, the toolbox prepares the network and checks it.
- Not live traffic. Travel times are estimates, and a traffic profile comes from the user's own file.
- Not an OpenStreetMap editor. Repairs and merged streets go into a copy of the file, never to OpenStreetMap.
- Not a source of map data. Users bring their own extract and keep the credit and the license that come with it.

## When goals pull apart

Status: Approved, 2026-12-25. Say so when this order decided something.

1. A right route, or a clear warning. A network that is wrong without saying so is worse than one that was not built.
2. The user's data is safe: work on a copy, take a backup before an upgrade, never replace something in silence.
3. Say what is estimated or was not tested: speeds, delays, versions of ArcGIS and databases.
4. The rights of the data. OpenStreetMap is always credited, and nothing is added whose license does not allow it.
5. Works inside a plain ArcGIS Pro, with no extra packages.
6. Speed, inside the [targets](docs/performance.md#targets), then new tools.
