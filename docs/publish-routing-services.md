# Publish routing services

Use **Publish OSM Routing Services** with a built network in a file geodatabase or through
an enterprise geodatabase connection. Choose the scope first.

| Publish As | Result | Changes Portal routing defaults |
| --- | --- | --- |
| ArcGIS Enterprise routing services | The selected standard routing services, including map and geoprocessing services | Yes, on a federated site |
| Standalone routing service | One independent map service with Network Analysis (NAServer) | No |
| Service definition with network analysis (.sd) | An offline file for later upload | No |
| Validate existing standalone service | Four live checks against the named service | No |

A standalone routing service can be on a **federated** server. It is independent of the
organization's default services. A nonfederated server can also host a map service.
The server needs Network Analyst. Hosting the full utility suite requires Enterprise
11.0 or later. See [Esri's publishing options](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/publish-standard-routing-services.html).

## Before you start

1. Build the network with the time zone of your data. For Al Khobar use
   *Arab Standard Time*. Check directions, time and distance costs, travel modes and
   the time zone. Missing hierarchy is a warning. A missing truck mode means you
   cannot use Truck Time. These local checks do not test server access.
2. For referenced data, register the source first. Use a folder data store for a file
   geodatabase or a database data store for an enterprise connection. Make sure the
   server has the database client and permission to read the network, its sources
   and supporting tables. Avoid including unrelated data in a geodatabase you copy.
3. Use trusted HTTPS server and Portal base URLs. For example, use
   https://gis.example.com/server and https://gis.example.com/portal. For a nonfederated
   server, leave Portal URL blank and use a server account. Direct publishing needs
   access to the server admin endpoints for uploads, target inspection and the manifest.
   Use the offline workflow if your account or authentication provider cannot do this.
4. Select **Preview Publish** and run the tool. Read the messages for the destination,
   source policy, selected solvers, overwrite and organization impact. This local check
   does not sign in, contact the service, copy data, stage a definition or write a report.
   It cannot prove the registration, permissions or remote service identity.
   Clear preview only when ready to execute. Keep reports and service definitions private.

## Option A: ArcGIS Enterprise routing services

This operation changes **Organization → Settings → Utility services → Directions and
Routing**. To keep the current defaults, use an independent service instead.

1. Choose the registered **Folder or Database Data Store Item ID** and the relative
   **Network Dataset Path in the Data Store**. For a file source, specify the data store
   folder on the publisher or give a path such as /AlKhobar.gdb/OSM/OSM_ND. To copy a
   file geodatabase into a new directory under the registered folder, select **Copy the
   Geodatabase to the Data Store Folder**. The server will use that deployed copy.
   An existing destination is refused. If you copy into a subfolder of the registered
   folder, enter the full network path from the registered root. For example, copying to
   C:\GIS\Routing when C:\GIS is registered needs /Routing/AlKhobar.gdb/OSM/OSM_ND. Without
   a path the tool assumes the folder you select is the registered root. If machines use separate local folders, maintain
   matching files at the configured path on every participating machine.
2. For an enterprise database, use a database data store item, with no folder or file
   copy. The tool derives the relative path below the .sde connection and keeps database
   and owner qualifiers. For example, /owner.OSM/owner.OSM_ND. Supply a different
   registered relative path when the server mapping differs.
3. Supply a dedicated empty service folder, the selected solvers, Portal URL, ArcGIS
   Server URL and credentials. A complete configuration runs Esri's
   [Publish Routing Services](https://developers.arcgis.com/rest/services-reference/enterprise/publish-routing-services/)
   task. The account needs privileges to publish web tools and server layers and to
   configure routing. The task requires a token valid for at least 120 minutes. Allow
   the task to finish before opening Map Viewer to test directions.
4. To prepare instructions only, omit the connection settings, leave the copy box
   unchecked, and run with a relative path or the registered folder. The tool writes
   routing_services_request.txt. If you explicitly request a file copy it runs even
   without Portal credentials. Use preview for a read-only check.

Alternatively, follow [Configure routing services](https://doc.esri.com/en/arcgis-enterprise/latest/administer/configure-routing-services.html)
in Portal using the same item and path. Use all standard solvers for full client
integration. No live traffic layer is supplied.

## Option B: service definition with network analysis

Choose **Service definition with network analysis (.sd)** to stage a map with Route,
ClosestFacility, ServiceArea and ODCostMatrix. The network's default travel mode is
used. Service Area uses standard polygons. The original workflow defaults to **Copy
All Data**. You can instead choose **Reference Registered Data**. Staging is offline.
After uploading with Upload Service Definition or Server Manager, verify the actual
workspace in the server manifest. The toolbox does not publish or validate an offline
definition when you create it. A copied definition uses ArcGIS Pro's default compatibility
target (Enterprise 10.9.1 or earlier). A federated definition that references registered data
targets Enterprise 11.0 or later.

## Standalone routing service

1. Select an existing server folder and a unique service name (letters, numbers and
   underscores, up to 120 characters). Supply the server URL, account and, if federated,
   Portal URL. The tool stages and publishes the same four analysis layers as Option B.
2. Choose **Reference Registered Data** (default) to keep working with the registered
   network, or **Copy All Data** to transfer a snapshot. Independent publishing checks
   the live manifest for the network dataset name and data mode. Auxiliary solver tables
   may be copied even when the network is referenced. If this check fails the service may
   already exist. Inspect the reported URL and job before retrying.
3. Use **Overwrite Existing Service** only for a deliberate replacement. It requires
   [ArcGIS Server 11.5 or later](https://developers.arcgis.com/rest/services-reference/enterprise/publish-service-def/),
   the exact service name, a MapServer with Network Analysis enabled and an existing
   folder. Save the previous definition, data, configuration and permissions first.
   The tool checks the target before staging and again before submission. It verifies
   the returned Portal item IDs on a federated server. Review sharing, layer IDs,
   settings and dependent applications after an overwrite. This is a new deployment.
4. Read routing_service_result.txt and check the **Network data on the server** line. A
   registered data store can map to a different database from the publisher's, so the tool
   reports the server's dataset and location. For referenced data it adds **Not verified**
   when the manifest lists a different location for the publisher or lists none. Compare
   the location with your data store registration. A matching local path, such as
   C:\GIS\AlKhobar.gdb, can still be a separate copy on each machine. A validation error after a successful publication
   does not roll back or delete the service. Restore a known good version if necessary.

### If a publication job stops responding

The tool retries failed status checks. It stops after 12 failures in a row, or after 30
minutes for a standalone service and 180 minutes for the Enterprise suite. The job may still
be running, so the tool keeps the uploaded service definition or configuration file.

1. Open the job status URL in the messages or the report and wait for the job to end.
2. Check the target service folder. Do not publish again while the job is running, because
   the service may still appear.
3. After the job ends, delete the upload with the reported ID from the server's
   admin/uploads page if it is still listed.

If the server did not return a job ID, check the publication jobs in the server logs first.

### Advanced configuration

The **Advanced Configuration (JSON)** parameter accepts two different formats.
For the Enterprise suite start with the server's publishroutingservices.json and adjust
the [Esri routingServices properties](https://doc.esri.com/en/arcgis-enterprise/latest/administer/configure-routing-service-config-file.html).
The server validates the detailed settings. For an independent map, use only the
[service properties](https://developers.arcgis.com/rest/enterprise-administration/server/service/)
shown below. Times are positive integer seconds. The minimum instance count may be zero.

    {
      "minInstancesPerNode": 1,
      "maxInstancesPerNode": 2,
      "maxWaitTime": 60,
      "maxUsageTime": 600,
      "maxIdleTime": 1800
    }

The tool checks the supplied independent service properties against the live configuration.
Use settings suitable for your server capacity. Do not include credentials in a configuration file.

### Validate published services

Choose **Validate Published Services** at publication, or **Validate existing standalone
service** after an update to check it without uploading a definition. Provide two
distinct reachable WGS84 points as longitude,latitude pairs separated by a space,
for example 4.891,52.373 4.899,52.377 on an Amsterdam network. Use locations on your
network with a connected path in the default mode.

The tool checks route and closest facility paths, a two-unit service area polygon
(two minutes for Driving) and a positive origin-destination cost. An empty result,
warning, invalid geometry or partial response fails the check. With the Enterprise
suite only the selected map solvers are run. GPServer checks confirm the selected
tasks are advertised. They do not submit optimization jobs. Save the report before
another run in the same folder. Compare representative inputs before and after any
source update, including expected changes in travel cost and area.

## Update a published network

**Update OSM Network Dataset** does not disconnect users, stop services, switch data sources
or republish. Before changing a network, record its service URLs and save representative
Route and Service Area requests for comparison.

1. **Find the actual source.** Inspect the workspace containing the actual network in Server Manager or the
   [service manifest](https://developers.arcgis.com/rest/enterprise-administration/server/servicemanifest/).
   [NAServer is a capability of the map service](https://doc.esri.com/en/arcgis-enterprise/latest/administer/edit-routing-services-properties.html).
   Check the parent MapServer and any GPServer services using the network. For each workspace
   inspect `byReference` and the server-side connection. Even a registered data store can
   point to a different database or folder from the publisher's.
2. **Choose the deployment path.**
   - **Referenced data** (`byReference=true`). A compatible network at the same server path
     can keep its service URLs without republishing. Confirm the service account can read
     the replacement and the published layers and travel modes still match.
   - **Copied data** (`byReference=false`). Copy All Data packages a snapshot. Changing the original
     and restarting the service leaves that copy unchanged. [Overwrite or republish](https://pro.arcgis.com/en/pro-app/latest/help/sharing/overview/understanding-reference-registered-data-and-copy-all-data.htm)
     using the updated data. A different path or incompatible service definition also needs
     a separate deployment plan.
3. **Prepare and stop affected services.** [Preview any upgrade](user-guide.md#preview-and-apply-an-upgrade)
   and prepare a tested backup. For changes to the referenced network, schedule downtime,
   stop only services using the affected sources and close Pro maps, tables and edit sessions.
   Keep the data store registered. If a lock remains, identify readers on the named
   dataset, release them and retry. Disabling [schema locking](https://doc.esri.com/en/arcgis-enterprise/latest/administer/disabling-schema-locking-on-a-map-service.html)
   cannot clear locks held by other clients.
4. **Update and validate.** Update the registered workspace or deploy a validated replacement
   at the same path. For local file geodatabases on multiple server machines,
   [replace the geodatabase on every participating machine](https://doc.esri.com/en/arcgis-pro/latest/help/analysis/networks/gettraveldirections-geoprocessing-service-example.html)
   before restarting. Run **Check OSM Network** and check the expected changes locally.
5. **Restart and test.** Start the affected services. Check the original URLs for a
   compatible referenced deployment and rerun the [saved requests](using-routing-services.md).
   Use coordinates to locate inputs again because road IDs can change. Verify the route,
   reachable area and travel modes before reopening access. If checks fail, keep clients
   off the affected services and follow the [recovery procedure](user-guide.md#recover-a-previous-network).

## What each portal setting points at

After Option A, the portal fills these in for you. The task publishes into the service folder
(`Routing` here):

| Service in the `Routing` folder | Portal settings it serves |
| --- | --- |
| `NetworkAnalysis` (GPServer) | Analysis tools: Route, Closest facility, Service area, OD cost matrix, Location allocation, Fleet routing, Vehicle routing problem |
| `NetworkAnalysisSync` (GPServer) | Vehicle routing problem (Synchronous) and the other synchronous tools |
| `NetworkAnalysisUtilities` (GPServer) | Routing utilities (Synchronous): travel modes and tool settings for clients |
| `NetworkAnalysis` (MapServer + NAServer) | Network Analysis Services: Route, Closest facility, Service area, OD cost matrix layers |
| Network dataset layer | Feature Layer > Network dataset, used to locate inputs on the network |
| (none) | Traffic: not used with OpenStreetMap |

Snap to roads needs a network in a mobile geodatabase and is not part of this toolbox's output.

## Calling the services

Travel modes, exact and fast options, and example requests for every solver:
[Using the routing services](using-routing-services.md).

## References

- Esri: [Configure routing services](https://enterprise.arcgis.com/en/portal/latest/administer/windows/configure-routing-services.htm)
- Esri: [Publish Routing Services REST task](https://developers.arcgis.com/rest/services-reference/enterprise/publish-routing-services/)
- Esri: [Publish Routing Services utility](https://enterprise.arcgis.com/en/server/latest/develop/windows/publishing-routing-services.htm)
- Esri: [Publish standard routing services from ArcGIS Pro](https://pro.arcgis.com/en/pro-app/latest/help/analysis/networks/publish-standard-routing-services.htm)
