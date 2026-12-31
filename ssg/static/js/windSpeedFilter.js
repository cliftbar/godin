(() => {
    const slider = document.getElementById('inpt_minWindMph');
    const output = document.getElementById('out_minWindMph');

    function updateMinWind() {
        const mph = slider.valueAsNumber;
        output.value = mph;
        if (!loaded) {
            return;
        }

        // zValue is in knots. Scale by 100 to keep exact boundaries like 69 mph = 60 kt.
        const minKts = mph * 100 / 115;
        const filter = mph === 0 ? null : ['>=', ['get', 'zValue'], minKts];
        map.setFilter('storm-data-layer', filter);
        if (map.getLayer('animation-data-layer')) {
            map.setFilter('animation-data-layer', filter);
        }
    }

    // stormCalc.js creates the animation layer only when the first animation starts.
    function onAnimationLayerAdded() {
        if (loaded && map.getLayer('animation-data-layer')) {
            map.off('styledata', onAnimationLayerAdded);
            updateMinWind();
        }
    }

    slider.addEventListener('input', updateMinWind);
    if (!loaded) {
        map.once('load', updateMinWind);
    }
    map.on('styledata', onAnimationLayerAdded);
    updateMinWind();
})();
