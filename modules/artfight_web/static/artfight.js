/* Artfight pages for the Echo web admin. Static, CSP safe, no frameworks.

   - Day editor (prompts, yaps): the calendar picks the day, one focused
     editor shows it, cells follow the text live (written, empty, too
     long, excerpt), a Discord markdown toolbar and role mentions.
   - Configuration: live calendar and world map while the dates and the
     prompt time change, the daily timeline in local time, the role card
     and the channel map follow the pickers.
   - Teams: the new team preview follows the name and role.
   - Results: one editor per result message, placeholder chips, reset
     to default, live placeholder checks and a live preview rendered by
     the same code the bot posts with.
   - Scoring: the rules and the formula, refreshed live from the server
     (the bot's own scoring code): problems, the visual formula, the
     calculator, the worked examples and the bonus days.
   Builds on window.EchoControls (controls.js) and window.EchoTz (tz.js). */

(function () {
    'use strict';

    const controls = () => window.EchoControls || {};

    function firstLine(text, length) {
        const line = text.trim().split('\n')[0].trim();
        if (line.length <= (length || 70)) return line;
        const cut = line.slice(0, length || 70);
        const space = cut.lastIndexOf(' ');
        return (space > 20 ? cut.slice(0, space) : cut) + '...';
    }

    /* replace a range keeping the browser's undo history where possible */
    function replaceRange(area, start, end, text, selectStart, selectEnd) {
        area.focus();
        area.setSelectionRange(start, end);
        let done = false;
        try {
            done = document.execCommand && document.execCommand('insertText', false, text);
        } catch (error) {
            done = false;
        }
        if (!done) {
            area.setRangeText(text, start, end, 'end');
            area.dispatchEvent(new Event('input', { bubbles: true }));
        }
        if (selectStart !== undefined) area.setSelectionRange(selectStart, selectEnd);
    }

    function wrapSelection(area, marker) {
        const start = area.selectionStart;
        const end = area.selectionEnd;
        const value = area.value;
        const inner = value.slice(start, end);
        const before = value.slice(start - marker.length, start);
        const after = value.slice(end, end + marker.length);

        if (before === marker && after === marker) {
            // already wrapped: unwrap
            replaceRange(area, start - marker.length, end + marker.length, inner,
                start - marker.length, end - marker.length);
        } else {
            replaceRange(area, start, end, marker + inner + marker,
                start + marker.length, end + marker.length);
        }
    }

    function prefixLines(area, prefix) {
        const value = area.value;
        const start = value.lastIndexOf('\n', area.selectionStart - 1) + 1;
        let end = value.indexOf('\n', area.selectionEnd);
        if (end === -1) end = value.length;
        const lines = value.slice(start, end).split('\n');
        const all = lines.every((line) => line.startsWith(prefix));
        const next = lines.map((line) => (all ? line.slice(prefix.length) : prefix + line)).join('\n');
        replaceRange(area, start, end, next, start, start + next.length);
    }

    function insertAtCursor(area, text) {
        const start = area.selectionStart;
        const end = area.selectionEnd;
        const before = area.value.slice(0, start);
        const pad = before && !/\s$/.test(before) ? ' ' : '';
        replaceRange(area, start, end, pad + text + ' ', start + pad.length + text.length + 1, start + pad.length + text.length + 1);
    }

    /* ---------- day editor ---------- */

    function initDayEditor() {
        const form = document.querySelector('[data-day-editor]');
        if (!form) return;

        const activeField = form.querySelector('[data-active-day]');
        const cells = Array.from(form.querySelectorAll('.day-cell[data-day]'));
        const panes = Array.from(form.querySelectorAll('[data-day-pane]'));
        const title = form.querySelector('[data-editor-title]');
        const prev = form.querySelector('[data-day-step="-1"]');
        const next = form.querySelector('[data-day-step="1"]');
        const editorGroup = form.querySelector('.editor-group');
        const total = panes.length;

        const current = () => parseInt(activeField.value, 10) || 1;
        const areaOf = (day) => form.querySelector('#day_' + day);
        const cellOf = (day) => cells.find((cell) => cell.dataset.day === String(day));

        function updateCell(day) {
            const area = areaOf(day);
            const cell = cellOf(day);
            if (!area || !cell) return;
            const value = area.value.trim();
            const limit = parseInt(area.dataset.limit || '0', 10);
            cell.classList.toggle('is-written', !!value);
            cell.classList.toggle('is-empty', !value);
            cell.classList.toggle('is-over', !!limit && area.value.length > limit);
            const excerpt = cell.querySelector('[data-dc-excerpt]');
            if (excerpt) excerpt.textContent = value ? firstLine(value) : excerpt.dataset.empty;
        }

        function select(day, options) {
            const settings = options || {};
            const target = Math.max(1, Math.min(total, day));
            activeField.value = String(target);

            panes.forEach((pane) => pane.classList.toggle('is-active', pane.dataset.dayPane === String(target)));
            cells.forEach((cell) => {
                const on = cell.dataset.day === String(target);
                cell.classList.toggle('is-active', on);
                if (on) cell.setAttribute('aria-current', 'true'); else cell.removeAttribute('aria-current');
            });

            const pane = panes.find((entry) => entry.dataset.dayPane === String(target));
            if (title && pane) title.textContent = pane.dataset.title;
            if (prev) prev.href = '?day=' + Math.max(1, target - 1);
            if (next) next.href = '?day=' + Math.min(total, target + 1);
            if (prev) prev.classList.toggle('is-disabled', target <= 1);
            if (next) next.classList.toggle('is-disabled', target >= total);

            const area = areaOf(target);
            if (editorGroup) editorGroup.classList.toggle('is-final', !!(pane && pane.hasAttribute('data-final')));
            if (area && area.tagName === 'TEXTAREA' && controls().grow) controls().grow(area);
            if (settings.scroll && editorGroup) {
                const rect = editorGroup.getBoundingClientRect();
                if (rect.top < 0 || rect.top > window.innerHeight - 160) editorGroup.scrollIntoView({ block: 'start', behavior: 'smooth' });
            }
            if (settings.focus && area && area.tagName === 'TEXTAREA') area.focus({ preventScroll: !!settings.scroll });
            if (settings.silent) return;
            try { history.replaceState(null, '', '?day=' + target); } catch (error) {}
            document.dispatchEvent(new CustomEvent('echo-day-change', { detail: { day: target } }));
        }

        cells.forEach((cell) => {
            cell.addEventListener('click', (event) => {
                event.preventDefault();
                select(parseInt(cell.dataset.day, 10), { focus: true, scroll: true });
            });
        });

        [prev, next].forEach((button, index) => {
            if (!button) return;
            button.addEventListener('click', (event) => {
                event.preventDefault();
                select(current() + (index === 0 ? -1 : 1), { focus: true });
            });
        });

        form.addEventListener('input', (event) => {
            const match = /^day_(\d+)$/.exec(event.target.name || '');
            if (match) updateCell(match[1]);
        });

        // a prompt stored on the last day is never sent: offer to clear it
        form.querySelectorAll('[data-clear-final]').forEach((button) => {
            button.addEventListener('click', () => {
                const field = form.querySelector('#' + button.dataset.clearFinal);
                const box = button.closest('[data-final-stored]');
                if (!field) return;
                field.value = '';
                field.dispatchEvent(new Event('input', { bubbles: true }));
                if (box) {
                    box.classList.add('is-cleared');
                    box.querySelector('.final-day-stored-text').textContent = 'Cleared, save to remove it for good.';
                    button.hidden = true;
                }
            });
        });

        // toolbar: markdown wrappers, quote lines, role mentions
        const activeArea = () => areaOf(current());
        form.querySelectorAll('[data-md]').forEach((button) => {
            button.addEventListener('mousedown', (event) => event.preventDefault());
            button.addEventListener('click', () => {
                const area = activeArea();
                if (area) wrapSelection(area, button.dataset.md);
            });
        });
        form.querySelectorAll('[data-md-line]').forEach((button) => {
            button.addEventListener('mousedown', (event) => event.preventDefault());
            button.addEventListener('click', () => {
                const area = activeArea();
                if (area) prefixLines(area, button.dataset.mdLine);
            });
        });

        const mention = form.querySelector('select[data-mention]');
        if (mention) {
            mention.addEventListener('change', () => {
                const area = activeArea();
                if (mention.value && area) insertAtCursor(area, '<@&' + mention.value + '>');
                mention.value = '';
                mention.dispatchEvent(new Event('aero-refresh'));
            });
        }

        form.addEventListener('keydown', (event) => {
            if (!(event.ctrlKey || event.metaKey) || event.altKey || !/^day_\d+$/.test(event.target.name || '')) return;
            const marker = { b: '**', i: '*', u: '__' }[event.key.toLowerCase()];
            if (marker) {
                event.preventDefault();
                wrapSelection(event.target, marker);
            }
        });

        // each day's post moment, mirrored into the visitor's own time
        form.querySelectorAll('[data-post-note][data-time]').forEach((note) => {
            const date = /^(\d{4})-(\d{2})-(\d{2})$/.exec(note.dataset.date || '');
            const time = /^(\d{2}):(\d{2})$/.exec(note.dataset.time || '');
            if (!date || !time) return;
            const moment = new Date(Date.UTC(+date[1], +date[2] - 1, +date[3], +time[1], +time[2]));
            try {
                const local = moment.toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
                note.textContent = note.textContent.replace(/\.$/, '') + ', ' + local + ' your time.';
            } catch (error) {}
        });

        cells.forEach((cell) => updateCell(cell.dataset.day));
        select(current(), { silent: true });
    }

    /* ---------- configuration ---------- */

    const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July',
        'August', 'September', 'October', 'November', 'December'];
    const WEEKDAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
    const DAY_MS = 86400000;

    function parseDate(value) {
        const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value || '');
        return match ? Date.UTC(+match[1], +match[2] - 1, +match[3]) : null;
    }

    function longDate(stamp) {
        const date = new Date(stamp);
        return WEEKDAYS[date.getUTCDay()] + ' ' + date.getUTCDate() + ' ' + MONTHS[date.getUTCMonth()];
    }

    function element(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    /* the same markup as _calendar.html, Sunday first, at most three months */
    function renderCalendar(container, start, end) {
        container.textContent = '';
        if (start === null || end === null || end < start) {
            container.appendChild(element('p', 'muted cal-empty', 'The calendar appears once both dates are set.'));
            return;
        }

        const now = new Date();
        const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
        const gadget = element('div', 'cal-gadget');
        let year = new Date(start).getUTCFullYear();
        let month = new Date(start).getUTCMonth();
        const last = new Date(end);

        for (let count = 0; count < 3; count++) {
            if (year > last.getUTCFullYear() || (year === last.getUTCFullYear() && month > last.getUTCMonth())) break;
            const box = element('div', 'cal-month');
            box.appendChild(element('div', 'cal-label', MONTHS[month] + ' ' + year));
            const table = element('table', 'cal-grid');
            const head = element('tr', 'cal-dow');
            'SMTWTFS'.split('').forEach((letter) => head.appendChild(element('th', '', letter)));
            table.appendChild(head);

            const first = Date.UTC(year, month, 1);
            const days = new Date(Date.UTC(year, month + 1, 0)).getUTCDate();
            const lead = new Date(first).getUTCDay();
            const slots = Math.ceil((lead + days) / 7) * 7;
            let row = null;
            for (let slot = 0; slot < slots; slot++) {
                if (slot % 7 === 0) { row = element('tr'); table.appendChild(row); }
                const dayNumber = slot - lead + 1;
                const cell = element('td', 'cal-cell');
                if (dayNumber < 1 || dayNumber > days) {
                    cell.classList.add('cal-blank');
                } else {
                    const stamp = Date.UTC(year, month, dayNumber);
                    cell.appendChild(element('span', 'cal-daynum', String(dayNumber)));
                    if (stamp === today) cell.classList.add('cal-today');
                    if (stamp >= start && stamp <= end) {
                        const artfightDay = Math.round((stamp - start) / DAY_MS) + 1;
                        cell.classList.add('cal-in');
                        cell.appendChild(element('span', 'cal-afday', String(artfightDay)));
                        if (stamp === end) {
                            cell.classList.add('cal-final');
                            cell.title = 'Last day: final results';
                        } else {
                            cell.title = 'Artfight day ' + artfightDay;
                        }
                    }
                }
                row.appendChild(cell);
            }
            box.appendChild(table);
            gadget.appendChild(box);
            month++;
            if (month > 11) { month = 0; year++; }
        }
        container.appendChild(gadget);
    }

    function localTime(hours, minutes) {
        const now = new Date();
        const moment = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), hours, minutes));
        try {
            return moment.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
        } catch (error) {
            return '--:--';
        }
    }

    function pad(value) {
        return (value < 10 ? '0' : '') + value;
    }

    function initSchedule() {
        const startInput = document.querySelector('[data-start-date]');
        const endInput = document.querySelector('[data-end-date]');
        const timeInput = document.querySelector('[data-prompt-time]');
        if (!startInput || !endInput || !timeInput) return;

        const summary = document.querySelector('[data-schedule-summary]');
        const calendar = document.querySelector('[data-live-calendar]');
        const map = document.querySelector('[data-live-map] .tz-map');
        const steps = Array.from(document.querySelectorAll('[data-timeline] .tl-step'));

        function updateDates() {
            const start = parseDate(startInput.value);
            const end = parseDate(endInput.value);
            if (summary) {
                summary.classList.remove('is-problem');
                if (start === null || end === null) {
                    summary.textContent = 'Pick a start and an end date to schedule the artfight.';
                } else if (end < start) {
                    summary.textContent = 'The end date is before the start date, this cannot be saved.';
                    summary.classList.add('is-problem');
                } else if (Math.round((end - start) / DAY_MS) + 1 > 62) {
                    summary.textContent = 'An artfight can last at most 62 days, this cannot be saved.';
                    summary.classList.add('is-problem');
                } else {
                    const days = Math.round((end - start) / DAY_MS) + 1;
                    summary.textContent = days + (days === 1 ? ' day, ' : ' days, ') + longDate(start) + ' to ' + longDate(end) +
                        (days > 1 ? '. The last day posts the final results.' : '. A one day artfight only posts the final results.');
                }
            }
            if (calendar) renderCalendar(calendar, start, end);
        }

        const hint = document.querySelector('[data-prompt-local]');
        let zone = '';
        try { zone = Intl.DateTimeFormat().resolvedOptions().timeZone || ''; } catch (error) {}

        function updateTime() {
            const match = /^(\d{1,2}):(\d{2})/.exec(timeInput.value || '');
            if (hint) {
                if (!match) {
                    hint.textContent = 'Pick a time in UTC, its local time shows here.';
                } else {
                    const now = new Date();
                    const moment = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), +match[1], +match[2]));
                    const dayShift = moment.getDate() - now.getUTCDate();
                    const shift = dayShift > 0 || dayShift < -20 ? ', the next day' : (dayShift < 0 || dayShift > 20 ? ', the day before' : '');
                    hint.textContent = 'That is ' + localTime(+match[1], +match[2]) + ' your time' + (zone ? ' (' + zone + ')' : '') + shift + '.';
                }
            }
            if (map && window.EchoTz) window.EchoTz.setMapTime(map, match ? pad(+match[1]) + ':' + match[2] : '');
            steps.forEach((step) => {
                const local = step.querySelector('[data-tl-local]');
                const utc = step.querySelector('[data-tl-utc]');
                if (!match) {
                    if (local) local.textContent = '--:--';
                    if (utc) utc.textContent = 'no prompt time';
                    return;
                }
                const total = (+match[1] * 60 + +match[2] - (parseInt(step.dataset.offset, 10) || 0) + 1440) % 1440;
                const hours = Math.floor(total / 60);
                const minutes = total % 60;
                if (local) local.textContent = localTime(hours, minutes);
                if (utc) utc.textContent = pad(hours) + ':' + pad(minutes) + ' UTC';
            });
        }

        startInput.addEventListener('input', updateDates);
        endInput.addEventListener('input', updateDates);
        startInput.addEventListener('change', updateDates);
        endInput.addEventListener('change', updateDates);
        timeInput.addEventListener('input', updateTime);
        timeInput.addEventListener('change', updateTime);
        updateDates();
        updateTime();
    }

    function initRoleCard() {
        const select = document.querySelector('select[data-role-select]');
        const card = document.querySelector('[data-role-card]');
        if (!select || !card) return;

        const pill = card.querySelector('[data-role-pill]');
        const fact = (name) => card.querySelector('[data-fact="' + name + '"]');

        function line(target, level, text) {
            target.textContent = '';
            const icon = element('span', 'state-icon sm state-' + level);
            icon.setAttribute('aria-hidden', 'true');
            target.append(icon, element('span', '', text));
            target.hidden = false;
        }

        select.addEventListener('change', () => {
            const option = select.selectedOptions[0];
            if (!option || !option.value) {
                card.hidden = true;
                return;
            }
            card.hidden = false;
            pill.textContent = '@' + option.textContent.trim();
            pill.className = 'role-card-pill role-c-' + option.value;

            const members = fact('members');
            if (option.dataset.members !== undefined) {
                const count = parseInt(option.dataset.members, 10);
                members.textContent = count + (count === 1 ? ' member has it' : ' members have it');
                members.hidden = false;
            } else {
                members.hidden = true;
            }

            const assign = fact('assign');
            if (option.dataset.assignable === undefined) assign.hidden = true;
            else if (option.dataset.assignable === '1') line(assign, 'ok', 'Echo can give it out');
            else line(assign, 'bad', 'Echo cannot give it out, ' + (option.dataset.problem || 'check its permissions'));

            const ping = fact('ping');
            if (option.dataset.pingable === undefined) ping.hidden = true;
            else if (option.dataset.pingable === '1') line(ping, 'ok', 'The daily ping notifies its members');
            else line(ping, 'warn', 'The ping reaches nobody, the role is not mentionable');
        });
    }

    function initPointsSample() {
        const input = document.querySelector('[data-points-input]');
        const sample = document.querySelector('[data-points-sample]');
        if (!input || !sample) return;
        input.addEventListener('input', () => { sample.textContent = input.value.trim() || 'points'; });
    }

    function initChannelMap() {
        const map = document.querySelector('[data-channel-map]');
        if (!map) return;
        const selects = Array.from(document.querySelectorAll('select[data-channel-select]'));

        function update(scroll) {
            const picked = {};
            selects.forEach((select) => { picked[select.dataset.channelSelect] = select.value; });
            map.querySelectorAll('[data-cm-channel]').forEach((row) => {
                let any = false;
                row.querySelectorAll('[data-cm-tag]').forEach((tag) => {
                    const on = picked[tag.dataset.cmTag] === row.dataset.cmChannel;
                    tag.hidden = !on;
                    any = any || on;
                });
                row.classList.toggle('is-picked', any);
                if (any && scroll) {
                    const list = map.querySelector('.cm-list');
                    if (list) {
                        const top = row.offsetTop - list.offsetTop;
                        if (top < list.scrollTop || top > list.scrollTop + list.clientHeight - row.offsetHeight) list.scrollTop = top - 30;
                    }
                }
            });
        }

        selects.forEach((select) => select.addEventListener('change', () => update(true)));
        update(false);
    }

    /* ---------- teams ---------- */

    function initAddTeam() {
        const form = document.querySelector('[data-add-team]');
        if (!form) return;
        const nameInput = form.querySelector('[data-team-name]');
        const roleSelect = form.querySelector('[data-team-role]');
        const name = form.querySelector('[data-new-team-name]');
        const fill = form.querySelector('[data-new-team-fill]');

        const update = () => {
            name.textContent = nameInput.value.trim() || 'New team';
            name.className = 'score-name' + (roleSelect.value ? ' role-c-' + roleSelect.value : '');
            fill.className = 'score-fill ' + (roleSelect.value ? 'p-20 role-bg-' + roleSelect.value : 'p-0');
        };
        nameInput.addEventListener('input', update);
        roleSelect.addEventListener('change', update);
        update();
    }

    /* ---------- results messages ---------- */

    const LOOSE = /\{\{\s*([^{}]*?)\s*\}\}/g;
    const TEAM_SLOT = /^team[1-9]_(name|mention|score)$/;

    function checkTemplate(area) {
        const status = document.querySelector('[data-status-for="' + area.id + '"]');
        const allowed = (area.dataset.placeholders || '').split(' ');
        const unknown = [];
        let match;
        LOOSE.lastIndex = 0;
        while ((match = LOOSE.exec(area.value))) {
            const name = match[1].trim();
            const ok = allowed.indexOf(name) !== -1 || (area.hasAttribute('data-team-slots') && TEAM_SLOT.test(name));
            if (!ok && unknown.indexOf(name) === -1) unknown.push(name);
        }
        const empty = area.hasAttribute('data-required') && !area.value.trim();
        const changed = area.value.trim() !== (area.dataset.default || '').trim();
        area.classList.toggle('is-invalid', unknown.length > 0 || empty);
        const reset = document.querySelector('[data-reset-for="' + area.id + '"]');
        if (reset) reset.disabled = !changed;
        if (!status) return;
        status.className = 'tpl-status';
        if (empty) {
            status.textContent = 'This one cannot be empty.';
            status.classList.add('is-bad');
        } else if (unknown.length) {
            status.textContent = unknown.map((name) => '{{' + name + '}}').join(', ') + (unknown.length === 1 ? ' is' : ' are') + ' not available here, it would stay empty.';
            status.classList.add('is-bad');
        } else if (!area.value.trim()) {
            status.textContent = 'Empty, this part is left out.';
        } else {
            status.textContent = changed ? 'Changed from the default.' : 'The default.';
            if (changed) status.classList.add('is-changed');
        }
    }

    function initResults() {
        const form = document.querySelector('[data-results-editor]');
        if (!form) return;
        const box = document.getElementById('live-preview');
        const activeField = form.querySelector('[data-active-part]');
        const mode = form.querySelector('[data-preview-mode]');
        const cards = Array.from(form.querySelectorAll('.part-card[data-part]'));
        const panes = Array.from(form.querySelectorAll('[data-part-pane]'));
        const areas = Array.from(form.querySelectorAll('textarea.tpl-area'));
        let timer = null;
        let ticket = 0;

        function refresh() {
            const body = new FormData(form);
            body.set('part', activeField.value);
            body.set('mode', mode ? mode.value : 'current');
            const mine = ++ticket;
            fetch(form.dataset.renderUrl, { method: 'POST', body: body, credentials: 'same-origin' })
                .then((response) => (response.ok ? response.text() : Promise.reject()))
                .then((html) => {
                    if (mine !== ticket) return;
                    box.innerHTML = html;
                    if (controls().localizeTimes) controls().localizeTimes(box);
                })
                .catch(() => {});
        }
        const schedule = (delay) => { clearTimeout(timer); timer = setTimeout(refresh, delay === undefined ? 250 : delay); };

        function badges() {
            cards.forEach((card) => {
                const changed = areas.some((area) => area.dataset.partOf === card.dataset.part &&
                    area.value.trim() !== (area.dataset.default || '').trim());
                const badge = card.querySelector('[data-part-badge]');
                if (badge) badge.hidden = !changed;
            });
        }

        function select(part) {
            activeField.value = part;
            cards.forEach((card) => {
                const on = card.dataset.part === part;
                card.classList.toggle('is-active', on);
                card.setAttribute('aria-selected', on ? 'true' : 'false');
            });
            panes.forEach((pane) => pane.classList.toggle('is-active', pane.dataset.partPane === part));
            areas.filter((area) => area.dataset.partOf === part).forEach((area) => controls().grow && controls().grow(area));
            try { history.replaceState(null, '', '?part=' + part); } catch (error) {}
            schedule(0);
        }

        cards.forEach((card) => card.addEventListener('click', (event) => {
            event.preventDefault();
            select(card.dataset.part);
        }));
        if (mode) mode.addEventListener('change', () => schedule(0));

        form.querySelectorAll('.ph-chip[data-insert]').forEach((chip) => {
            chip.addEventListener('mousedown', (event) => event.preventDefault());
            chip.addEventListener('click', () => {
                const area = document.getElementById(chip.dataset.for);
                if (!area) return;
                const at = area.selectionStart;
                const end = at + chip.dataset.insert.length;
                replaceRange(area, at, area.selectionEnd, chip.dataset.insert, end, end);
            });
        });

        form.querySelectorAll('[data-reset-for]').forEach((button) => {
            button.addEventListener('click', () => {
                const area = document.getElementById(button.dataset.resetFor);
                if (!area) return;
                area.focus();
                area.select();
                replaceRange(area, 0, area.value.length, area.dataset.default || '');
            });
        });

        form.addEventListener('input', (event) => {
            if (!event.target.classList.contains('tpl-area')) return;
            checkTemplate(event.target);
            badges();
            schedule();
        });

        areas.forEach(checkTemplate);
    }

    /* ---------- scoring ---------- */

    function initScoring() {
        const form = document.querySelector('[data-scoring-editor]');
        if (!form) return;
        const slots = {
            formula: form.querySelector('[data-formula-view]'),
            calculator: form.querySelector('[data-calc-result]'),
            examples: form.querySelector('[data-examples]'),
            bonus: form.querySelector('[data-bonus-strip]')
        };
        const problemsBox = form.querySelector('[data-problems]');
        const problemList = form.querySelector('[data-problem-list]');
        const typeList = form.querySelector('[data-type-list]');
        const typeTemplate = form.querySelector('[data-type-template]');
        const calcTypes = form.querySelector('[data-calc-types]');
        const formula = form.querySelector('[data-formula]');
        let timer = null;
        let ticket = 0;

        function refresh() {
            const mine = ++ticket;
            fetch(form.dataset.calcUrl, { method: 'POST', body: new FormData(form), credentials: 'same-origin' })
                .then((response) => (response.ok ? response.json() : Promise.reject()))
                .then((data) => {
                    if (mine !== ticket) return;
                    Object.keys(slots).forEach((name) => { if (slots[name] && data[name] !== undefined) slots[name].innerHTML = data[name]; });
                    problemList.textContent = '';
                    (data.problems || []).forEach((problem) => problemList.appendChild(element('li', '', problem)));
                    problemsBox.hidden = !(data.problems || []).length;
                    formula.classList.toggle('is-invalid', (data.problems || []).length > 0);
                })
                .catch(() => {});
        }
        const schedule = (delay) => { clearTimeout(timer); timer = setTimeout(refresh, delay === undefined ? 300 : delay); };

        function percentOf(value) {
            const number = parseFloat(String(value).replace(',', '.'));
            if (isNaN(number)) return '--';
            return (Math.round(number * 10000) / 100) + '%';
        }

        function hints() {
            form.querySelectorAll('input[data-percent-hint]').forEach((input) => {
                const hint = form.querySelector('[data-hint-for="' + input.id + '"]');
                if (hint) hint.textContent = percentOf(input.value);
            });
            form.querySelectorAll('input[data-times-hint]').forEach((input) => {
                const hint = form.querySelector('[data-hint-for="' + input.id + '"]');
                const number = parseFloat(String(input.value).replace(',', '.'));
                if (hint) hint.textContent = isNaN(number) ? '--' : '\u00d7' + (Math.round(number * 100) / 100);
            });
            form.querySelectorAll('[data-percent-of]').forEach((span) => {
                const input = document.getElementById(span.dataset.percentOf);
                if (input) span.textContent = percentOf(input.value);
            });
            form.querySelectorAll('[data-value-of]').forEach((span) => {
                const input = document.getElementById(span.dataset.valueOf);
                if (input) span.textContent = input.value || '0';
            });
            const sentence = form.querySelector('[data-cap-sentence]');
            const cap = document.getElementById('r-character_cap');
            const days = document.getElementById('r-character_cap_days');
            if (sentence && cap && days) {
                sentence.textContent = '';
                if (parseInt(days.value, 10) > 0) {
                    sentence.append('Up to ', element('strong', '', cap.value), ' characters per piece on days 1 to ',
                        element('strong', '', days.value), ', any number after that.');
                } else {
                    sentence.textContent = 'No character cap.';
                }
            }
        }

        // the calculator's type choices follow the type rows
        function syncTypes() {
            const rows = Array.from(typeList.querySelectorAll('.type-row'));
            const checked = calcTypes.querySelector('input:checked');
            let selected = checked ? parseInt(checked.value, 10) : rows.length - 1;
            if (selected >= rows.length) selected = rows.length - 1;
            calcTypes.querySelectorAll('.calc-type').forEach((label) => label.remove());
            rows.forEach((row, index) => {
                row.querySelector('.type-grip').textContent = String(index + 1);
                const name = row.querySelector('.type-name').value.trim() || 'Unnamed type';
                const label = element('label', 'calc-type');
                const radio = document.createElement('input');
                radio.type = 'radio';
                radio.name = 'calc_type';
                radio.value = String(index);
                radio.setAttribute('data-no-dirty', '');
                radio.checked = index === selected;
                label.append(radio, element('span', '', name));
                calcTypes.appendChild(label);
            });
            typeList.querySelectorAll('[data-type-remove]').forEach((button) => { button.disabled = rows.length <= 1; });
        }

        form.querySelector('[data-type-add]').addEventListener('click', () => {
            if (typeList.children.length >= 25) return;
            const row = typeTemplate.content.firstElementChild.cloneNode(true);
            typeList.appendChild(row);
            syncTypes();
            row.querySelector('.type-name').focus();
            form.dispatchEvent(new Event('input', { bubbles: true }));
        });
        typeList.addEventListener('click', (event) => {
            const button = event.target.closest('[data-type-remove]');
            if (!button || typeList.children.length <= 1) return;
            button.closest('.type-row').remove();
            syncTypes();
            form.dispatchEvent(new Event('input', { bubbles: true }));
        });

        form.querySelectorAll('.ph-chip[data-insert][data-for="r-formula"]').forEach((chip) => {
            chip.addEventListener('mousedown', (event) => event.preventDefault());
            chip.addEventListener('click', () => {
                const at = formula.selectionStart;
                const before = formula.value.slice(0, at);
                const text = (before && !/[\s(]$/.test(before) ? ' ' : '') + chip.dataset.insert;
                replaceRange(formula, at, formula.selectionEnd, text, at + text.length, at + text.length);
            });
        });
        const reset = form.querySelector('[data-formula-reset]');
        if (reset) {
            reset.addEventListener('click', () => {
                formula.focus();
                formula.select();
                replaceRange(formula, 0, formula.value.length, reset.dataset.default || '');
            });
        }

        form.addEventListener('input', (event) => {
            if (event.target.classList && event.target.classList.contains('type-name')) syncTypes();
            hints();
            schedule();
        });
        form.addEventListener('change', () => schedule());
        hints();
        syncTypes();
    }

    /* ---------- the join message phases ---------- */

    function initJoinPreview() {
        const form = document.querySelector('[data-join-form]');
        if (!form) return;
        const tabs = Array.from(form.querySelectorAll('[data-join-tab]'));
        const panes = Array.from(form.querySelectorAll('[data-join-pane]'));
        const closeDay = form.querySelector('[data-close-day]');

        // escape first, then the common inline markdown, like the server side renderer
        const render = (value) => value
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
            .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
            .replace(/__(.+?)__/g, '<u>$1</u>')
            .replace(/(^|[^*])\*([^*\n]+?)\*(?!\*)/g, '$1<em>$2</em>')
            .replace(/~~(.+?)~~/g, '<s>$1</s>');

        function preview(area) {
            const target = form.querySelector('[data-join-preview="' + area.dataset.joinText + '"]');
            if (!target) return;
            const day = closeDay ? (closeDay.value || '0') : '';
            target.innerHTML = render(area.value.split('{{close_day}}').join(day));
        }

        tabs.forEach((tab) => tab.addEventListener('click', () => {
            tabs.forEach((other) => {
                const on = other === tab;
                other.classList.toggle('is-active', on);
                other.setAttribute('aria-selected', on ? 'true' : 'false');
            });
            panes.forEach((pane) => pane.classList.toggle('is-active', pane.dataset.joinPane === tab.dataset.joinTab));
            const area = form.querySelector('[data-join-pane="' + tab.dataset.joinTab + '"] textarea');
            if (area && controls().grow) controls().grow(area);
        }));

        form.querySelectorAll('[data-join-text]').forEach((area) => area.addEventListener('input', () => preview(area)));
        if (closeDay) {
            closeDay.addEventListener('input', () => {
                form.querySelectorAll('[data-join-text]').forEach(preview);
                const starts = form.querySelector('[data-phase-starts="closed"]');
                const day = parseInt(closeDay.value, 10);
                if (starts) starts.textContent = day > 1 ? 'From the prompt of day ' + day : 'Not used, joining stays open';
            });
        }
    }

    /* images that Discord no longer has show a calm placeholder */
    function initPieceImages() {
        document.querySelectorAll('img[data-piece-image]').forEach((img) => {
            const mark = () => {
                img.classList.add('is-broken');
                if (img.parentElement) img.parentElement.classList.add('is-broken');
            };
            if (img.complete && img.naturalWidth === 0 && img.getAttribute('src')) mark();
            img.addEventListener('error', mark);
        });
    }

    document.addEventListener('DOMContentLoaded', () => {
        initPieceImages();
        initJoinPreview();
        initDayEditor();
        initResults();
        initScoring();
        initSchedule();
        initRoleCard();
        initPointsSample();
        initChannelMap();
        initAddTeam();
    });
})();
