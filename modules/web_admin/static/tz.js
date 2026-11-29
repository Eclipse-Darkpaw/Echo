/* Echo Web Admin timezone aid: fills in the prompt time world map
   (.tz-map) with each city's local time and the visitor's own, renders
   a UTC time across the common world regions (.tz-aid) and mirrors UTC
   dates into the visitor's local time (.tz-date). Static and CSP-safe;
   zone math uses the browser's Intl implementation so daylight saving
   is correct. */

(function () {
    'use strict';

    const REGIONS = [
        ['Americas', [['Los Angeles', 'America/Los_Angeles'], ['New York', 'America/New_York']]],
        ['Europe', [['London', 'Europe/London'], ['Berlin', 'Europe/Berlin']]],
        ['Asia', [['Dubai', 'Asia/Dubai'], ['Tokyo', 'Asia/Tokyo']]],
        ['Oceania', [['Sydney', 'Australia/Sydney']]]
    ];

    function timeIn(zone, hours, minutes) {
        const now = new Date();
        const reference = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), hours, minutes));
        try {
            return new Intl.DateTimeFormat('en-GB', {
                timeZone: zone, hour: '2-digit', minute: '2-digit', hour12: false
            }).format(reference);
        } catch (error) {
            return '--:--';
        }
    }

    function renderZoneAid(element) {
        const parts = element.dataset.utcTime.split(':');
        const hours = parseInt(parts[0], 10);
        const minutes = parseInt(parts[1] || '0', 10);

        let ownZone = '';
        try {
            ownZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
        } catch (error) {}

        const strip = document.createElement('div');
        strip.className = 'tz-strip';

        if (ownZone) {
            const own = segment('You', timeIn(ownZone, hours, minutes));
            own.classList.add('tz-you');
            own.title = ownZone;
            strip.appendChild(own);
        }
        strip.appendChild(segment('UTC', pad(hours) + ':' + pad(minutes)));

        for (const [region, zones] of REGIONS) {
            const times = zones.map(([city, zone]) => city + ' ' + timeIn(zone, hours, minutes));
            strip.appendChild(segment(region, times.join(' \u00b7 ')));
        }

        element.appendChild(strip);
    }

    function segment(region, text) {
        const el = document.createElement('span');
        el.className = 'tz-seg';
        const label = document.createElement('span');
        label.className = 'tz-region';
        label.textContent = region;
        const body = document.createElement('span');
        body.textContent = text;
        el.appendChild(label);
        el.appendChild(body);
        return el;
    }

    function renderLocalDate(element) {
        const reference = new Date(element.dataset.utcDatetime);
        if (isNaN(reference.getTime())) return;
        try {
            element.textContent = '(your time: ' + reference.toLocaleString(undefined, {
                dateStyle: 'medium', timeStyle: 'short'
            }) + ')';
        } catch (error) {}
    }

    function pad(value) {
        return value < 10 ? '0' + value : String(value);
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('.tz-aid[data-utc-time]').forEach(renderZoneAid);
        document.querySelectorAll('.tz-date[data-utc-datetime]').forEach(renderLocalDate);

        document.querySelectorAll('.tz-map').forEach(renderZoneMap);
    });

    function renderZoneMap(mapElement) {
        mapElement.querySelectorAll('.tm-slot[data-x]').forEach((slot) => {
            slot.style.left = slot.dataset.x + '%';
            slot.style.top = slot.dataset.y + '%';
        });

        const utcTime = mapElement.querySelector('.tz-map-head strong');
        if (!utcTime) return;

        const parts = utcTime.textContent.trim().split(':');
        const hours = parseInt(parts[0], 10);
        const minutes = parseInt(parts[1] || '0', 10);
        const unset = isNaN(hours) || isNaN(minutes);
        mapElement.classList.toggle('tz-map-unset', unset);

        mapElement.querySelectorAll('[data-tz]').forEach((slot) => {
            slot.textContent = unset ? '--:--' : timeIn(slot.dataset.tz, hours, minutes);
        });

        const self = mapElement.querySelector('[data-tz-self]');
        if (!self) return;

        let ownZone = '';
        try {
            ownZone = Intl.DateTimeFormat().resolvedOptions().timeZone;
        } catch (error) {}

        if (unset) {
            self.textContent = 'Pick a prompt time to see it around the world';
        } else if (ownZone) {
            self.textContent = 'Your time: ' + timeIn(ownZone, hours, minutes) + ' (' + ownZone + ')';
        } else {
            self.textContent = 'Your local time could not be determined';
        }
    }

    /* live re-timing for the configuration page: same map, new time */
    function setMapTime(mapElement, value) {
        const text = /^\d{1,2}:\d{2}/.test(value || '') ? value.slice(0, 5) : '--:--';
        const head = mapElement.querySelector('.tz-map-head strong');
        const chip = mapElement.querySelector('.tm-utc');
        if (head) head.textContent = text + ' UTC';
        if (chip) chip.textContent = text + ' UTC';
        renderZoneMap(mapElement);
    }

    window.EchoTz = { setMapTime: setMapTime, timeIn: timeIn };
})();
