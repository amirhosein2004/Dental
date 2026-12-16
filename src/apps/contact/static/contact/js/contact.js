(function () {
    'use strict';

    function showMap(el, key) {
        const center = [Number(el.dataset.mapLng), Number(el.dataset.mapLat)];
        if (!center.every(Number.isFinite) || Math.abs(center[0]) > 180 || Math.abs(center[1]) > 90) return;

        let map;
        const fallback = el.nextElementSibling;
        function unavailable() {
            clearTimeout(timeout);
            el.hidden = true;
            fallback.hidden = false;
            map?.remove();
        }

        const timeout = setTimeout(unavailable, 15000);
        try {
            el.hidden = false;
            fallback.hidden = true;
            map = new maplibregl.Map({
                container: el,
                style: 'https://tile-vector.services.balad.ir/styles/vector.json?api_key=' + encodeURIComponent(key),
                center,
                zoom: 15,
                minZoom: 3,
                scrollZoom: false,
                cooperativeGestures: true,
                attributionControl: { compact: false },
            });
            map.once('load', () => clearTimeout(timeout));
            map.on('error', event => {
                if (!map.getStyle()?.layers?.length || [401, 403, 429].includes(event.error?.status)) {
                    unavailable();
                }
            });
            map.addControl(new maplibregl.NavigationControl());
            const pin = document.createElement('img');
            pin.src = el.dataset.logo;
            pin.alt = el.dataset.mapLabel;
            pin.className = 'ctc-map__pin';
            new maplibregl.Marker({ element: pin }).setLngLat(center).addTo(map);
        } catch {
            // WebGL can be unavailable even when the browser loads MapLibre.
            unavailable();
        }
    }

    function initMaps() {
        document.querySelectorAll('[data-copy-address]').forEach(button => {
            if (!navigator.clipboard) return;
            button.hidden = false;
            button.addEventListener('click', async () => {
                try {
                    await navigator.clipboard.writeText(button.dataset.copyAddress);
                    button.textContent = 'کپی شد';
                } catch {
                    button.textContent = 'کپی نشد';
                }
                setTimeout(() => { button.textContent = 'کپی آدرس'; }, 2000);
            });
        });

        const script = document.querySelector('[data-balad-key]');
        if (!script || !window.maplibregl) return;
        const { baladKey, rtl } = script.dataset;
        maplibregl.setRTLTextPlugin(new URL(rtl, document.baseURI).href, true)
            .catch(() => console.warn('Map labels could not load the RTL plugin.'));
        const observer = new IntersectionObserver(entries => {
            entries.forEach(entry => {
                if (!entry.isIntersecting) return;
                observer.unobserve(entry.target);
                showMap(entry.target.querySelector('[data-map-lat]'), baladKey);
            });
        }, { rootMargin: '200px' });
        document.querySelectorAll('[data-map-lat]').forEach(el => observer.observe(el.parentElement));
    }

    function initForm() {
        const form = document.querySelector('.needs-validation');
        if (!form) return;

        form.addEventListener('submit', function (event) {
            if (!form.checkValidity()) {
                event.preventDefault();
                event.stopPropagation();
                form.classList.add('was-validated');
            }
        }, false);

        form.querySelectorAll('.form-control').forEach(function (input) {
            input.addEventListener('blur', function () {
                if (!input.checkValidity() && !input.classList.contains('shake')) {
                    input.classList.add('shake');
                    setTimeout(function () { input.classList.remove('shake'); }, 300);
                }
            });
        });
    }

    function init() {
        initForm();
        initMaps();
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
