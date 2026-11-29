/* Echo Web Admin controls. Static, CSP-safe, no frameworks.

   - Aero dropdowns: themed, searchable, keyboard driven pickers that
     render like Discord's (channels grouped by category with a hash,
     roles as @name in their color). The native select stays in the
     DOM, hidden, so forms submit unchanged; real change events fire.
   - Unsaved changes bar: Discord style "careful, you have unsaved
     changes" with Reset and Save for forms marked data-dirty-track.
   - Editors: auto growing textareas, character counters against
     Discord's limits, and a live preview that follows the day being
     edited (plugins announce day switches with an echo-day-change
     event and the active day in a [data-active-day] field).
   - Message times in previews shown in the viewer's local time.
   - Windows 7 task dialogs: confirmations for destructive forms
     (data-confirm), choices with command links (data-choice plus a
     <template data-choices>) and page dialogs opened by
     [data-dialog-open] (also reachable without script via :target).
   - Score steppers with a new total preview (data-stepper) and list
     filters (data-filter-list).
   Shared helpers are exposed as window.EchoControls for plugin scripts. */

(function () {
    'use strict';

    const SEARCH_THRESHOLD = 7;

    /* --- aero dropdown --- */

    function optionLabel(option) {
        if (option.hasAttribute('data-role')) return '@' + option.textContent.trim();
        return option.textContent.trim();
    }

    function buildWidget(select) {
        if (select.dataset.aeroBuilt === '1') return;
        select.dataset.aeroBuilt = '1';
        select.classList.add('aero-native');
        select.hidden = true;

        const box = document.createElement('div');
        box.className = 'aero-box';

        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'aero-widget';
        button.setAttribute('aria-haspopup', 'listbox');
        button.setAttribute('aria-expanded', 'false');
        const label = document.createElement('span');
        label.className = 'aero-widget-label';
        const caret = document.createElement('span');
        caret.className = 'aero-caret';
        button.append(label, caret);

        const labelFor = select.id ? document.querySelector('label[for="' + select.id + '"]') : null;
        if (labelFor) {
            if (!labelFor.id) labelFor.id = select.id + '-label';
            button.setAttribute('aria-labelledby', labelFor.id);
        }

        const popup = document.createElement('div');
        popup.className = 'aero-popup';
        popup.setAttribute('role', 'listbox');

        const optionCount = select.options.length;
        let search = null;
        if (optionCount >= SEARCH_THRESHOLD) {
            search = document.createElement('input');
            search.type = 'text';
            search.className = 'aero-search';
            search.placeholder = 'Search';
            search.setAttribute('aria-label', 'Search options');
            search.autocomplete = 'off';
            popup.appendChild(search);
        }

        const list = document.createElement('div');
        list.className = 'aero-list';
        popup.appendChild(list);

        const empty = document.createElement('div');
        empty.className = 'aero-empty';
        empty.textContent = 'Nothing matches';
        empty.hidden = true;
        popup.appendChild(empty);

        const rows = [];
        const headers = [];

        function addOption(option, header) {
            const row = document.createElement('div');
            row.className = 'aero-opt';
            row.setAttribute('role', 'option');
            if (!option.value) row.classList.add('aero-placeholder');

            if (option.hasAttribute('data-channel')) {
                const hash = document.createElement('span');
                hash.className = 'aero-hash';
                hash.textContent = '#';
                row.appendChild(hash);
            }

            const text = document.createElement('span');
            text.className = 'aero-opt-text';
            text.textContent = optionLabel(option);
            if (option.hasAttribute('data-role')) text.classList.add('role-c-' + option.value);
            row.appendChild(text);

            if (option.dataset.missing) {
                const note = document.createElement('span');
                note.className = 'aero-opt-note';
                note.textContent = 'cannot post';
                row.title = 'Echo is missing: ' + option.dataset.missing;
                row.appendChild(note);
            }

            row.addEventListener('mousedown', (event) => event.preventDefault());
            row.addEventListener('click', () => choose(option));
            list.appendChild(row);
            rows.push({ option, row, header, search: optionLabel(option).toLowerCase() });
        }

        for (const child of select.children) {
            if (child.tagName === 'OPTGROUP') {
                const header = document.createElement('div');
                header.className = 'aero-group';
                header.textContent = child.label;
                list.appendChild(header);
                headers.push(header);
                for (const option of child.children) addOption(option, header);
            } else if (child.tagName === 'OPTION') {
                addOption(child, null);
            }
        }

        box.append(button, popup);
        select.insertAdjacentElement('afterend', box);

        let active = -1;

        function visibleRows() {
            return rows.filter((entry) => !entry.row.hidden);
        }

        function setActive(index) {
            const visible = visibleRows();
            rows.forEach((entry) => entry.row.classList.remove('active'));
            if (!visible.length) { active = -1; return; }
            active = Math.max(0, Math.min(index, visible.length - 1));
            const current = visible[active].row;
            current.classList.add('active');
            current.scrollIntoView({ block: 'nearest' });
        }

        function filter(term) {
            const needle = term.trim().toLowerCase();
            let shown = 0;
            for (const entry of rows) {
                const match = !needle || entry.search.includes(needle);
                entry.row.hidden = !match;
                if (match) shown++;
            }
            for (const header of headers) {
                header.hidden = !rows.some((entry) => entry.header === header && !entry.row.hidden);
            }
            empty.hidden = shown !== 0;
            setActive(0);
        }

        function refresh() {
            const selected = select.selectedOptions[0];
            label.textContent = selected ? optionLabel(selected) : '';
            label.className = 'aero-widget-label';
            if (selected && selected.hasAttribute('data-role')) label.classList.add('role-c-' + selected.value);
            if (selected && selected.hasAttribute('data-channel')) label.textContent = '#' + label.textContent;
            if (selected && !selected.value) label.classList.add('is-placeholder');
            for (const entry of rows) {
                entry.row.classList.toggle('selected', entry.option.selected);
                entry.row.setAttribute('aria-selected', entry.option.selected ? 'true' : 'false');
            }
        }

        const lifted = box.parentElement.closest('.group, .win-top, .md-toolbar, .action-center, .task-dialog');

        function open() {
            document.querySelectorAll('.aero-box.open').forEach((other) => {
                if (other !== box) other.dispatchEvent(new Event('aero-close'));
            });
            box.classList.remove('drop-up');
            box.classList.add('open');
            if (lifted) lifted.classList.add('has-open-popup');
            button.setAttribute('aria-expanded', 'true');

            const rect = popup.getBoundingClientRect();
            const buttonRect = button.getBoundingClientRect();
            if (rect.bottom > window.innerHeight && buttonRect.top > window.innerHeight - buttonRect.bottom) {
                box.classList.add('drop-up');
            }
            if (search) {
                search.value = '';
                filter('');
                search.focus();
            }
            const selectedIndex = visibleRows().findIndex((entry) => entry.option.selected);
            setActive(selectedIndex >= 0 ? selectedIndex : 0);
        }

        function close(focusButton) {
            if (!box.classList.contains('open')) return;
            box.classList.remove('open');
            if (lifted) lifted.classList.remove('has-open-popup');
            button.setAttribute('aria-expanded', 'false');
            if (focusButton) button.focus();
        }

        function choose(option) {
            const changed = select.value !== option.value;
            select.value = option.value;
            refresh();
            close(true);
            if (changed) select.dispatchEvent(new Event('change', { bubbles: true }));
        }

        function onKey(event) {
            const visible = visibleRows();
            if (event.key === 'ArrowDown') { event.preventDefault(); setActive(active + 1); }
            else if (event.key === 'ArrowUp') { event.preventDefault(); setActive(active - 1); }
            else if (event.key === 'Home') { event.preventDefault(); setActive(0); }
            else if (event.key === 'End') { event.preventDefault(); setActive(visible.length - 1); }
            else if (event.key === 'Enter') {
                event.preventDefault();
                if (visible[active]) choose(visible[active].option);
            } else if (event.key === 'Escape') { event.preventDefault(); close(true); }
            else if (event.key === 'Tab') { close(false); }
        }

        button.addEventListener('click', () => (box.classList.contains('open') ? close(true) : open()));
        button.addEventListener('keydown', (event) => {
            if (!box.classList.contains('open') && ['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) {
                event.preventDefault();
                open();
                return;
            }
            if (box.classList.contains('open')) onKey(event);
        });
        if (search) {
            search.addEventListener('input', () => filter(search.value));
            search.addEventListener('keydown', onKey);
        }
        box.addEventListener('aero-close', () => close(false));
        document.addEventListener('mousedown', (event) => {
            if (!box.contains(event.target)) close(false);
        });
        select.addEventListener('change', refresh);
        select.addEventListener('aero-refresh', refresh);

        refresh();
    }

    /* --- textareas: auto grow and character counters --- */

    function grow(area) {
        if (area.offsetParent === null) return;   // hidden editors grow when shown
        area.style.height = 'auto';
        area.style.height = (area.scrollHeight + 2) + 'px';
    }

    function count(area) {
        const counter = document.querySelector('[data-count-for="' + area.id + '"]');
        if (!counter) return;
        const limit = parseInt(area.dataset.limit || '0', 10);
        const used = area.value.length;
        counter.textContent = limit ? used + ' / ' + limit : String(used);
        counter.classList.toggle('near', limit && used > limit * 0.9 && used <= limit);
        counter.classList.toggle('over', limit && used > limit);
        counter.classList.toggle('idle', used === 0);
    }

    function initEditors() {
        document.querySelectorAll('textarea[data-autogrow]').forEach((area) => {
            grow(area);
            count(area);
            area.addEventListener('input', () => { grow(area); count(area); });
        });
        let resizeTimer = null;
        window.addEventListener('resize', () => {
            clearTimeout(resizeTimer);
            resizeTimer = setTimeout(() => document.querySelectorAll('textarea[data-autogrow]').forEach(grow), 120);
        });
    }

    /* --- previews: live fragments and local message times --- */

    function localizeTimes(root) {
        root.querySelectorAll('[data-msg-time]').forEach((el) => {
            const parts = el.dataset.msgTime.split(':');
            const now = new Date();
            const moment = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(),
                parseInt(parts[0], 10), parseInt(parts[1] || '0', 10)));
            try {
                el.textContent = 'Today at ' + moment.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
            } catch (error) {}
        });
    }

    function initLivePreview() {
        const box = document.getElementById('live-preview');
        if (!box) return;

        const kind = box.dataset.previewKind;
        const url = box.dataset.previewUrl;
        if (['status', 'prompt', 'yap'].indexOf(kind) === -1) return;   // plugins drive other previews
        let timer = null;
        let latest = 0;

        const activeDay = () => {
            const field = document.querySelector('[data-active-day]');
            return field ? field.value : '1';
        };

        const query = () => {
            if (kind === 'status') {
                const name = document.querySelector('input[name="points_name"]');
                return 'points_name=' + encodeURIComponent(name ? name.value : '');
            }
            const day = activeDay();
            const input = document.querySelector('[name="day_' + day + '"]');
            return 'day=' + encodeURIComponent(day) + '&text=' + encodeURIComponent(input ? input.value : '');
        };

        const refresh = () => {
            const ticket = ++latest;
            // a pane can say it has nothing to preview (the artfight's last day)
            const off = document.querySelector('.is-active[data-preview-off]');
            if (off) {
                box.textContent = '';
                const note = document.createElement('p');
                note.className = 'discord-empty';
                note.textContent = off.dataset.previewOff;
                box.appendChild(note);
                return;
            }
            fetch(url + '?' + query())
                .then((response) => (response.ok ? response.text() : Promise.reject()))
                .then((html) => {
                    if (ticket !== latest) return;
                    box.innerHTML = html;
                    localizeTimes(box);
                })
                .catch(() => {});
        };

        const schedule = (delay) => {
            clearTimeout(timer);
            timer = setTimeout(refresh, delay === undefined ? 220 : delay);
        };

        if (kind === 'status') {
            const name = document.querySelector('input[name="points_name"]');
            if (name) name.addEventListener('input', () => schedule());
            return;
        }

        document.addEventListener('echo-day-change', () => schedule(0));
        const form = document.querySelector('[data-preview-form]');
        if (form) {
            form.addEventListener('input', (event) => {
                if (event.target.name && event.target.name.indexOf('day_') === 0) schedule();
            });
        }
    }

    /* --- unsaved changes bar --- */

    /* every tracked field by name and position (several fields can share a
       name), checkboxes and radios by whether they are checked */
    function trackedFields(form) {
        const seen = {};
        const out = [];
        for (const field of form.elements) {
            if (!field.name || field.name === 'csrf_token' || field.hasAttribute('data-no-dirty') || field.type === 'submit' || field.type === 'button') continue;
            const index = seen[field.name] = (seen[field.name] || 0) + 1;
            out.push({ key: field.name + '#' + index, field: field });
        }
        return out;
    }

    function fieldState(field) {
        return field.type === 'checkbox' || field.type === 'radio' ? (field.checked ? '1' : '0') : field.value;
    }

    function snapshot(form) {
        const values = {};
        trackedFields(form).forEach((entry) => { values[entry.key] = fieldState(entry.field); });
        return values;
    }

    function initDirtyTracking() {
        const forms = Array.from(document.querySelectorAll('form[data-dirty-track]'));
        if (!forms.length) return;

        const bar = document.createElement('div');
        bar.className = 'unsaved-bar';
        bar.setAttribute('role', 'status');
        bar.hidden = true;
        const text = document.createElement('span');
        text.className = 'unsaved-text';
        text.textContent = 'Careful, you have unsaved changes!';
        const reset = document.createElement('button');
        reset.type = 'button';
        reset.className = 'btn btn-small btn-secondary';
        reset.textContent = 'Reset';
        const save = document.createElement('button');
        save.type = 'button';
        save.className = 'btn btn-small';
        save.textContent = 'Save changes';
        bar.append(text, reset, save);
        (document.querySelector('.content-pane') || document.body).appendChild(bar);

        const initial = new Map(forms.map((form) => [form, snapshot(form)]));
        let submitting = false;

        const dirtyForm = () => forms.find((form) => {
            const now = snapshot(form);
            const before = initial.get(form);
            const keys = Object.keys(now);
            return keys.length !== Object.keys(before).length || keys.some((key) => now[key] !== before[key]);
        });

        const update = () => {
            const dirty = dirtyForm();
            bar.hidden = !dirty;
            document.body.classList.toggle('has-unsaved', !!dirty);
        };

        forms.forEach((form) => {
            form.addEventListener('input', update);
            form.addEventListener('change', update);
            form.addEventListener('submit', () => { submitting = true; });
        });

        reset.addEventListener('click', () => {
            const reload = forms.some((form) => form.hasAttribute('data-reset-reload') && dirtyForm() === form);
            if (reload) {
                // forms whose rows were added or removed go back to the saved page
                submitting = true;
                window.location.reload();
                return;
            }
            forms.forEach((form) => {
                const before = initial.get(form);
                trackedFields(form).forEach((entry) => {
                    const field = entry.field;
                    if (!(entry.key in before) || fieldState(field) === before[entry.key]) return;
                    if (field.type === 'checkbox' || field.type === 'radio') field.checked = before[entry.key] === '1';
                    else field.value = before[entry.key];
                    if (field.tagName === 'SELECT') field.dispatchEvent(new Event('aero-refresh'));
                    field.dispatchEvent(new Event('input', { bubbles: true }));
                    field.dispatchEvent(new Event('change', { bubbles: true }));
                });
            });
            update();
        });

        save.addEventListener('click', () => {
            const form = dirtyForm();
            if (!form) return;
            submitting = true;
            if (form.requestSubmit) form.requestSubmit(); else form.submit();
        });

        window.addEventListener('beforeunload', (event) => {
            if (!submitting && dirtyForm()) {
                event.preventDefault();
                event.returnValue = '';
            }
        });
    }

    /* --- Windows 7 task dialogs --- */

    function focusables(root) {
        return Array.from(root.querySelectorAll('a[href], button:not([disabled]), input:not([type=hidden]):not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'))
            .filter((el) => el.offsetParent !== null || el === document.activeElement);
    }

    function trapFocus(dialog, event) {
        if (event.key !== 'Tab') return;
        const items = focusables(dialog);
        if (!items.length) return;
        const first = items[0];
        const last = items[items.length - 1];
        if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
        else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    }

    /* options: instruction, detail, icon ('warn'|'info'|'stop'), content (a node), buttons [{label, className, value}]
       resolves with the clicked button's value, or null when cancelled */
    function taskDialog(options) {
        return new Promise((resolve) => {
            const opener = document.activeElement;
            const overlay = document.createElement('div');
            overlay.className = 'dialog-overlay';
            const dialog = document.createElement('div');
            dialog.className = 'task-dialog';
            dialog.setAttribute('role', 'alertdialog');
            dialog.setAttribute('aria-modal', 'true');
            dialog.setAttribute('aria-labelledby', 'task-instruction');

            const bar = document.createElement('div');
            bar.className = 'dialog-titlebar';
            const title = document.createElement('span');
            title.className = 'dialog-title';
            title.textContent = 'Echo Web Admin';
            bar.appendChild(title);

            const body = document.createElement('div');
            body.className = 'dialog-body';
            const icon = document.createElement('span');
            icon.className = 'dialog-icon icon-' + (options.icon || 'warn');
            icon.setAttribute('aria-hidden', 'true');
            const texts = document.createElement('div');
            texts.className = 'dialog-text';
            const heading = document.createElement('h2');
            heading.className = 'dialog-instruction';
            heading.id = 'task-instruction';
            heading.textContent = options.instruction;
            texts.appendChild(heading);
            if (options.detail) {
                const paragraph = document.createElement('p');
                paragraph.textContent = options.detail;
                texts.appendChild(paragraph);
            }
            if (options.content) texts.appendChild(options.content);
            body.append(icon, texts);

            const buttons = document.createElement('div');
            buttons.className = 'dialog-buttons';
            let cancel = null;
            (options.buttons || []).forEach((spec) => {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'btn ' + (spec.className || '');
                button.textContent = spec.label;
                button.addEventListener('click', () => close(spec.value === undefined ? null : spec.value));
                if (spec.value === null) cancel = button;
                buttons.appendChild(button);
            });

            dialog.append(bar, body, buttons);
            overlay.appendChild(dialog);
            document.body.appendChild(overlay);
            dialog.querySelectorAll('[data-value]').forEach((link) => {
                link.addEventListener('click', () => close(link.dataset.value));
            });
            (cancel || focusables(dialog)[0] || dialog).focus();

            function close(answer) {
                overlay.remove();
                if (opener && opener.focus) opener.focus();
                resolve(answer);
            }
            overlay.addEventListener('mousedown', (event) => { if (event.target === overlay) close(null); });
            dialog.addEventListener('keydown', (event) => {
                if (event.key === 'Escape') { event.preventDefault(); close(null); }
                trapFocus(dialog, event);
            });
        });
    }

    function confirmDialog(message, actionLabel) {
        const split = message.indexOf('?');
        return taskDialog({
            instruction: split > 0 ? message.slice(0, split + 1) : message,
            detail: split > 0 ? message.slice(split + 1).trim() : '',
            buttons: [
                { label: actionLabel || 'OK', className: 'btn-danger', value: 'yes' },
                { label: 'Cancel', className: 'btn-secondary', value: null }
            ]
        }).then((answer) => answer === 'yes');
    }

    function submitConfirmed(form) {
        form.dataset.confirmed = '1';
        if (form.requestSubmit) form.requestSubmit(); else form.submit();
    }

    function initConfirms() {
        document.querySelectorAll('form[data-confirm]').forEach((form) => {
            form.addEventListener('submit', (event) => {
                if (form.dataset.confirmed === '1') return;
                event.preventDefault();
                confirmDialog(form.dataset.confirm, form.dataset.confirmAction).then((yes) => {
                    if (yes) submitConfirmed(form);
                });
            });
        });

        // choices: the form's <template data-choices> holds command links with data-value
        document.querySelectorAll('form[data-choice]').forEach((form) => {
            form.addEventListener('submit', (event) => {
                if (form.dataset.confirmed === '1') return;
                event.preventDefault();
                const template = form.querySelector('template[data-choices]');
                const links = document.createElement('div');
                links.className = 'command-links';
                if (template) links.appendChild(template.content.cloneNode(true));
                taskDialog({
                    instruction: form.dataset.choice,
                    detail: form.dataset.choiceDetail || '',
                    content: links,
                    buttons: [{ label: 'Cancel', className: 'btn-secondary', value: null }]
                }).then((value) => {
                    if (value === null) return;
                    const field = form.querySelector('[name="' + form.dataset.choiceField + '"]');
                    if (field) field.value = value;
                    submitConfirmed(form);
                });
            });
        });
    }

    /* page dialogs: a .page-dialog overlay in the page, opened by [data-dialog-open="id"] */
    function initPageDialogs() {
        const open = (dialog, opener) => {
            dialog.classList.add('is-open');
            dialog._opener = opener || null;
            const first = focusables(dialog).find((el) => el.tagName === 'INPUT' || el.tagName === 'SELECT' || el.tagName === 'TEXTAREA');
            (first || focusables(dialog)[0] || dialog).focus();
        };
        const close = (dialog) => {
            dialog.classList.remove('is-open');
            if (location.hash === '#' + dialog.id) {
                try { history.replaceState(null, '', location.pathname + location.search); } catch (error) {}
            }
            if (dialog._opener && dialog._opener.focus) dialog._opener.focus();
        };

        document.querySelectorAll('.page-dialog').forEach((dialog) => {
            dialog.addEventListener('keydown', (event) => {
                if (event.key === 'Escape') { event.preventDefault(); close(dialog); }
                trapFocus(dialog, event);
            });
            dialog.addEventListener('mousedown', (event) => { if (event.target === dialog) close(dialog); });
            dialog.querySelectorAll('[data-dialog-close]').forEach((link) => {
                link.addEventListener('click', (event) => { event.preventDefault(); close(dialog); });
            });
            if (location.hash === '#' + dialog.id) open(dialog, null);
        });
        document.querySelectorAll('[data-dialog-open]').forEach((trigger) => {
            trigger.addEventListener('click', (event) => {
                const dialog = document.getElementById(trigger.dataset.dialogOpen);
                if (!dialog) return;
                event.preventDefault();
                open(dialog, trigger);
            });
        });
    }

    /* --- score steppers: +/- buttons and the resulting total --- */

    function initSteppers() {
        document.querySelectorAll('form[data-stepper]').forEach((form) => {
            const input = form.querySelector('input[name="delta"]');
            const result = form.querySelector('[data-stepper-result]');
            const base = parseInt(form.dataset.base || '0', 10) || 0;
            if (!input) return;

            const render = () => {
                if (!result) return;
                const delta = parseInt(input.value || '0', 10) || 0;
                result.classList.toggle('is-up', delta > 0);
                result.classList.toggle('is-down', delta < 0);
                result.textContent = '';
                if (!delta) {
                    result.textContent = 'stays at ' + base;
                    return;
                }
                const total = document.createElement('strong');
                total.textContent = String(base + delta);
                result.append(base + ' \u2192 ', total);
            };

            form.querySelectorAll('[data-step]').forEach((button) => {
                button.addEventListener('click', () => {
                    input.value = String((parseInt(input.value || '0', 10) || 0) + parseInt(button.dataset.step, 10));
                    render();
                });
            });
            input.addEventListener('input', render);
            render();
        });
    }

    /* --- list filters --- */

    function initFilters() {
        document.querySelectorAll('[data-filter-list]').forEach((input) => {
            const list = document.getElementById(input.dataset.filterList);
            if (!list) return;
            input.addEventListener('input', () => {
                const needle = input.value.trim().toLowerCase();
                list.querySelectorAll('[data-filter-text]').forEach((row) => {
                    row.hidden = !!needle && !row.dataset.filterText.includes(needle);
                });
            });
        });
    }

    window.EchoControls = { grow: grow, count: count, confirm: confirmDialog, dialog: taskDialog, localizeTimes: localizeTimes };

    document.addEventListener('DOMContentLoaded', () => {
        document.querySelectorAll('select.aero-select').forEach(buildWidget);
        initEditors();
        localizeTimes(document);
        initLivePreview();
        initDirtyTracking();
        initConfirms();
        initPageDialogs();
        initSteppers();
        initFilters();
    });
})();
