---
title: Map
layout: blank
draft: false
---
# Storm Calculator
[Standalone Page](/html/storm_calc.html)

### Notes
- Track interpolation goes 12hrs into the past, 24 hours into the future, in a straight line, based of the Forward speed.  It also decreases the wind speed using linear interpolation until its 1/3 the starting speed at landfall
- Double-click the map to set the landfall point
- Track must be created before the animation will run
- Point size and opacity only affects the static layer from "Calculate"
- Drag Minimum Wind Speed to hide wind points below the selected speed in both the static map and the animation. Set it to 0 to show all available points. The track stays visible.

{{< importPartial "mapping_partial.html" >}}
