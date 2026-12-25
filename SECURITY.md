# Security policy

## Supported versions

Only the latest release receives fixes.

## Reporting a vulnerability

Please report security problems privately through GitHub's
**Security > Report a vulnerability** form in this repository, not in a public issue.

The toolbox runs locally inside ArcGIS Pro. It reads OSM files you choose, writes to the
geodatabase you choose, and only opens a network connection in these cases:

- **Download OSM Extract** connects to the URL you enter.
- **Check Streets With GPS Tracks** connects to `tiles.mapillary.com` when you give a Mapillary token. It sends
  the token and the numbers of the map tiles of your area. Your own tracks are never sent.
- The tools that publish a routing service connect to the server and portal you enter.
