# Enterprise geodatabases

Create OSM Network Dataset, Update OSM Network Dataset, Check OSM Network and the step tools also
write to an enterprise geodatabase in PostgreSQL, SQL Server or Oracle. Pick a database connection
file (`.sde`) as **Output Geodatabase**.

## Before you start

- ArcGIS Pro Standard or Advanced, with the Network Analyst extension. Basic cannot create feature
  classes, feature datasets or tables in an enterprise geodatabase
  ([ArcGIS Pro license levels](https://pro.arcgis.com/en/pro-app/latest/get-started/license-levels.htm))
  or run [Register As Versioned](https://pro.arcgis.com/en/pro-app/latest/tool-reference/data-management/register-as-versioned.htm).
  See [Licensing](../README.md#licensing).
- ArcGIS Pro needs the database client for the DBMS: PostgreSQL works out of the box, SQL Server
  needs the Microsoft ODBC Driver for SQL Server and Oracle needs the Oracle Client (for example
  Instant Client, 64-bit). See Esri's *Connect to a database* topics for the supported versions.
- Connect as the user that will own the data. That user needs the privileges to create feature
  classes, tables and feature datasets in the geodatabase (see Esri's *Privileges for geodatabases*
  topic for your DBMS) and to register data as versioned.
- Use one owner (schema) per network: feature class names are unique for an owner, as in a file
  geodatabase.

## What is different from a file geodatabase

| | File geodatabase | Enterprise geodatabase |
|---|---|---|
| Names | `Roads`, `Roads_Turns` | qualified by the owner, for example `OWNER.Roads` or `database.owner.Roads` |
| Versioning | not applicable | the feature dataset is created **nonversioned**, then registered as **traditional versioned** once the network is built |
| Update OSM Network Dataset | edit session on the file geodatabase | edit session on the version of the connection (normally DEFAULT) |

Why versioning: Esri's [Create Network Dataset](https://pro.arcgis.com/en/pro-app/latest/tool-reference/network-analyst/create-network-dataset.htm)
requires that the feature dataset and its sources are not versioned, and
[Enterprise data management strategies](https://pro.arcgis.com/en/pro-app/latest/help/data/geodatabases/overview/data-management-strategies.htm)
lists traditional versioning as the only editing model for network datasets in an enterprise
geodatabase. Linking turn restrictions (Update By Geometry) and reloading the roads are edits, so
the tool registers the feature dataset with
[Register As Versioned](https://pro.arcgis.com/en/pro-app/latest/tool-reference/data-management/register-as-versioned.htm)
(traditional, edits not moved to base) after the first build. Edits made by Update OSM Network
Dataset go to the delta tables, so compress the geodatabase regularly as for any traditional
versioned data.

Registering needs an exclusive schema lock: close maps, services and other connections that use
the feature dataset before you run Create OSM Network Dataset.

The barrier `access` tag is stored in a field called `osm_access`, because `ACCESS` is an
[Oracle SQL reserved word](https://docs.oracle.com/en/database/oracle/oracle-database/26/sqlrf/Oracle-SQL-Reserved-Words.html).

## Tested

Al Khobar extract (18,325 edges, 49 turn restrictions), ArcGIS Pro 3.8, enterprise geodatabases
release 12.2 on PostgreSQL 18.7 (PostGIS 3.7.0), SQL Server 2022 (16.0, CU27) and Oracle AI Database
26ai Free (23.26.3). In each one:
Create OSM Network Dataset, Check OSM Network (30 routes per travel mode), Update OSM Network
Dataset, Check OSM Network again and the routing service readiness check all passed, with 90 of
90 routes solved before and after the update.

Building is much slower than in a file geodatabase, because every feature is read over the
database connection: in this test Create took about 3 to 10 minutes and Update about 12 to 28
minutes, against well under a minute in a file geodatabase on the same machine. Run large areas
close to the database server.
