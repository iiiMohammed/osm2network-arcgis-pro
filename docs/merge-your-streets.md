# Merge your own streets: a worked example

This example fills a hole in an OpenStreetMap file with streets from another source, and then builds
the network. You need no data of your own: both files are in
[`examples/merge-streets`](../examples/merge-streets). Then do the same with your layer.

| File | What it is |
|---|---|
| `old-map.osm.pbf` | Central Amsterdam from OpenStreetMap, without the smaller streets of one district (213 ways, 17 km). It stands for a map that is older than your city. |
| `amsterdam-streets.zip` | 3,667 car streets of the same area from the Dutch national road file ([NWB](https://www.pdok.nl/introductie/-/article/nationaal-wegen-bestand-nwb-wegen)), as a shapefile. It stands for your own layer. |

![The map before and after the merge](images/merge-before-after.png)

## 1. Prepare your layer

1. Unzip `amsterdam-streets.zip` and add `amsterdam-streets.shp` to a map.
2. Look at the fields. You need to know which one holds the name, the class and the direction.

   | Field | Meaning in this layer |
   |---|---|
   | `sttNaam` | Street name |
   | `frc` | Functional road class: 3 is a main road, 7 the smallest street |
   | `rijrichtng` | Driving direction: `H` along the line, `T` against it, `B` both, `O` unknown |

Does your own layer also hold footpaths, footbridges or crossings? Map their values to `footway`,
`footbridge` or `crossing`. Leave out parking places, planned streets and footpaths without a class of
their own, with a definition query on the layer. The tool cannot know that a line without a class is a
footpath.

## 2. Open Merge Streets With OSM

1. **OSM File**: `old-map.osm.pbf`.
2. **Your Streets**: `amsterdam-streets`.
3. **Output OSM File**: a new file, for example `C:\GIS\Example\new-map.osm.pbf`.

## 3. Check the field mapping

The tool finds the name and the direction by itself. It does not know `frc`, so add that row.

| OSM Key | Your Field |
|---|---|
| `name` | `sttNaam` |
| `oneway` | `rijrichtng` |
| `highway` | `frc` |

## 4. Check the value mapping

After you add `frc`, its values appear in **Value Mapping**. Choose what each one means:

| OSM Key | Your Value | OSM Value |
|---|---|---|
| `highway` | 3 | `primary` |
| `highway` | 4 | `secondary` |
| `highway` | 5 | `tertiary` |
| `highway` | 6 | `residential` |
| `highway` | 7 | `residential` |
| `oneway` | H | `yes` |
| `oneway` | T | `-1` |
| `oneway` | B | `no` |

Rows can be missing when no street in the layer has that value. The class decides the speed of a new
street, so it is worth a minute. Streets that OpenStreetMap already has keep their class.

## 5. Run the tool

Give a feature class for **Output New Streets** and one for **Output Review Points**, and run. The
messages tell you what happened. For this example:

| Result | Value |
|---|---|
| Streets that both sources have | 197 km |
| New streets that were added | 24 km |
| Streets that OpenStreetMap closes to cars, not added | 7 km |
| Places to review | about 2,100, of which about 70 have priority 1 |

## 6. Look at the review points

Symbolize the points by `priority`. Start with priority 1: a route may be wrong there. The `advice`
field says what to do. Priority 2 means that the two sources disagree and OpenStreetMap was kept.
Priority 3 is for information.

![Review points of the example by priority](images/merge-review-points.png)

For each point decide who is right:

- **Your layer is wrong.** Correct it and run the tool again with new output names.
- **OpenStreetMap is wrong.** [Correct it there](https://www.openstreetmap.org/fixthemap), from what you
  know or have seen, so that the next download has it.
- **Both are right.** For example two streets that end close to each other do not meet. Leave it.

## 7. Build the network

Run **Create OSM Network Dataset** with `new-map.osm.pbf`. For a network that you already have, use
**Update OSM Network Dataset**. Then solve a few routes through the new streets.

## How good is the result?

The original file has the streets that `old-map.osm.pbf` lacks, so the result can be checked.
Driving times between 40 origins and 300 destinations, compared with the network of the original file:

| Network | Within 5% | More than 5% slower | More than 5% faster |
|---|---|---|---|
| Old map | 79.9% | 20.1% | 0.0% |
| Merged | 87.4% | 2.7% | 9.9% |

The merge does not give exactly the original network, because the two sources disagree in places. The
faster trips use short links that the road file has as a street and OpenStreetMap has not. Those are
the places that the review points are for.

## Use the data

- `old-map.osm.pbf` © OpenStreetMap contributors, [ODbL 1.0](https://www.openstreetmap.org/copyright).
- `amsterdam-streets.zip`: Nationaal Wegenbestand, Rijkswaterstaat, published on PDOK under
  [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/deed.nl). Downloaded on 24 December 2026.
- The merged file is derived from OpenStreetMap, so the ODbL applies to it.
- `make_example.py` in the same folder makes both files again from the sources.
