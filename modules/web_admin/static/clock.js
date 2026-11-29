/* Echo Web Admin analogue clock: a Vista sidebar style gadget.
   Hands are rotated through the CSSOM (CSP safe), the caption shows
   the visitor's own zone. */

(function () {
    'use strict';

    function update(clock) {
        const now = new Date();
        const seconds = now.getSeconds();
        const minutes = now.getMinutes() + seconds / 60;
        const hours = (now.getHours() % 12) + minutes / 60;

        const hourHand = clock.querySelector('.clock-h');
        const minuteHand = clock.querySelector('.clock-m');
        const secondHand = clock.querySelector('.clock-s');

        if (hourHand) hourHand.style.transform = 'rotate(' + (hours * 30) + 'deg)';
        if (minuteHand) minuteHand.style.transform = 'rotate(' + (minutes * 6) + 'deg)';
        if (secondHand) secondHand.style.transform = 'rotate(' + (seconds * 6) + 'deg)';
    }

    function caption(clock) {
        const caption = clock.querySelector('[data-clock-self]');
        if (!caption) return;
        try {
            const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
            caption.textContent = zone || 'Your time';
        } catch (error) {
            caption.textContent = 'Your time';
        }
    }

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('[data-clock]').forEach((clock) => {
            caption(clock);
            update(clock);
            setInterval(update, 1000, clock);
        });
    });
})();
