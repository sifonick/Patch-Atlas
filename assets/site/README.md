# Website code served from this repo

`map-canvas-widget.html` is the map canvas on the website's map page (Bubble page
`map_view`, element "Canvas Widget HTML"). The element only holds a small loader
that fetches this file at a pinned commit from jsDelivr (raw.githubusercontent as
fallback), puts the markup in the page and runs the script. To change the map,
edit this file, push it, and point the loader's commit at the new one.
