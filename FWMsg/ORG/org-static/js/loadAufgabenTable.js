/**
 * Aufgaben Table Loader - JSON-based dynamic table builder
 * Builds the complete task table from JSON data for better performance
 */

// ========================================
// UTILITY FUNCTIONS
// ========================================

/**
 * Get CSRF token from cookies
 */
function getCookie(name) {
    let cookieValue = null;
    if (document.cookie && document.cookie !== '') {
        const cookies = document.cookie.split(';');
        for (let i = 0; i < cookies.length; i++) {
            const cookie = cookies[i].trim();
            if (cookie.substring(0, name.length + 1) === (name + '=')) {
                cookieValue = decodeURIComponent(cookie.substring(name.length + 1));
                break;
            }
        }
    }
    return cookieValue;
}

/**
 * Format date to German format (dd.mm.yy)
 */
function formatDate(dateString) {
    if (!dateString) return '';
    const date = new Date(dateString);
    const day = String(date.getDate()).padStart(2, '0');
    const month = String(date.getMonth() + 1).padStart(2, '0');
    const year = String(date.getFullYear()).slice(-2);
    return `${day}.${month}.${year}`;
}

/**
 * Format date to full German format (dd.mm.yyyy)
 */
function formatDateFull(dateString) {
    if (!dateString) return '';
    const date = new Date(dateString);
    const day = String(date.getDate()).padStart(2, '0');
    const month = String(date.getMonth() + 1).padStart(2, '0');
    const year = date.getFullYear();
    return `${day}.${month}.${year}`;
}

/**
 * Compare dates (returns true if date1 <= date2)
 */
function isDateBeforeOrEqual(dateString1, dateString2) {
    if (!dateString1 || !dateString2) return false;
    const date1 = new Date(dateString1);
    const date2 = new Date(dateString2);
    return date1 <= date2;
}

/**
 * Create a DOM element.
 * attrs are set with setAttribute; keys like onClick/onInput become event
 * listeners; null/undefined/false values are skipped (true = empty attribute).
 * Children are nodes or strings; strings become text nodes. Nothing is ever
 * parsed as HTML, so data from the server cannot inject markup or scripts.
 */
function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
        if (value === null || value === undefined || value === false) continue;
        if (/^on[A-Z]/.test(key) && typeof value === 'function') {
            el.addEventListener(key.slice(2).toLowerCase(), value);
        } else {
            el.setAttribute(key, value === true ? '' : value);
        }
    }
    el.append(...children.flat(Infinity).filter(child => child !== null && child !== undefined && child !== false));
    return el;
}

/**
 * Bootstrap icon
 */
function icon(classes) {
    return h('i', { class: `bi ${classes}` });
}

/**
 * Build URL from template with ID substitution
 */
function buildUrl(urlTemplate, id) {
    return urlTemplate.replace('{id}', id);
}

/**
 * Build URL with query parameters
 */
function buildUrlWithNext(urlTemplate, id, nextUrl) {
    const url = buildUrl(urlTemplate, id);
    return `${url}?next=${nextUrl}`;
}

// ========================================
// TABLE BUILDER FUNCTIONS
// ========================================

/**
 * Build the complete table (DOM element) from JSON data
 */
function buildTableFromJSON(data) {
    const { users, aufgaben, user_aufgaben_assigned, user_aufgaben_eligible, today, current_person_cluster } = data;

    // Aufgabennamen für Modals
    window.AUFGABEN_NAMES = Object.fromEntries(aufgaben.map(aufgabe => [String(aufgabe.id), aufgabe.name]));
    window.AUFGABEN_MITUPLOAD = Object.fromEntries(aufgaben.map(aufgabe => [String(aufgabe.id), Boolean(aufgabe.mitupload)]));

    return h('div', { class: 'table-responsive table-scroll-viewport', id: 'table-scroll-container' },
        h('table', { class: 'table mb-0 align-middle table-borderless' },
            h('thead', {}, buildTableHeader(aufgaben, current_person_cluster)),
            h('tbody', {},
                buildTableRows(users, aufgaben, user_aufgaben_assigned, user_aufgaben_eligible, today),
                h('tr', { class: 'h-100' }),
            ),
        ),
    );
}

/**
 * Small icon with a Bootstrap tooltip (Bootstrap renders the title as text)
 */
function tooltipIcon(title, iconClasses) {
    return h('a', { class: 'btn p-0', 'data-bs-toggle': 'tooltip', 'data-bs-title': title }, icon(iconClasses));
}

/**
 * Build the header cell of one task
 */
function buildAufgabeHeader(aufgabe, person_cluster) {
    const hints = [];
    if (aufgabe.beschreibung) hints.push(tooltipIcon(`Beschreibung: ${aufgabe.beschreibung}`, 'bi-info-circle'));
    if (aufgabe.mitupload) hints.push(tooltipIcon('Diese Aufgabe erfordert eine Datei', 'bi-file-earmark-arrow-up text-success'));
    if (aufgabe.wiederholung) hints.push(tooltipIcon('Mit Wiederholung', 'bi-repeat'));

    return h('th', { class: 'text-center bg-white p-1 sticky-top border-end', style: 'box-shadow: 2px 2px 0 0 #dee2e6;' },
        h('div', { class: 'd-flex gap-1 align-items-center justify-content-center' },
            hints.length ? h('div', { class: 'd-flex gap-0 align-items-center flex-column' }, hints) : null,
            h('div', { class: 'dropdown d-inline' },
                h('button', { class: 'btn btn-sm dropdown-toggle p-0 d-flex align-items-center', type: 'button', 'data-bs-toggle': 'dropdown', 'aria-expanded': 'false' },
                    h('p', { class: 'text-wrap m-0' }, aufgabe.name),
                ),
                h('ul', { class: 'dropdown-menu z-1020' },
                    h('li', {},
                        h('a', { href: buildUrlWithNext(window.DJANGO_URLS.editAufgabe, aufgabe.id, window.DJANGO_URLS.listAufgabenTable), class: 'dropdown-item', onClick: () => saveTableViewState(null) },
                            icon('bi-pencil me-2'), ' Bearbeiten'),
                    ),
                    h('li', {},
                        h('a', { class: 'dropdown-item', 'data-bs-toggle': 'modal', 'data-bs-target': '#taskCountryModal', onClick: () => setTaskId(aufgabe.id, aufgabe.name) },
                            icon('bi-globe-americas me-2'), ' Einem Einsatzland zuweisen'),
                    ),
                    h('li', {},
                        h('button', { type: 'button', class: 'dropdown-item', onClick: () => assignTaskToAll(String(aufgabe.id), String(person_cluster)) },
                            icon('bi-people-fill me-2'), ' Allen zuweisen'),
                    ),
                    h('li', {}, h('hr', { class: 'dropdown-divider' })),
                    h('li', {},
                        h('button', { type: 'button', class: 'dropdown-item text-danger', onClick: () => showResetTaskModal(String(aufgabe.id), String(person_cluster)) },
                            icon('bi-arrow-counterclockwise me-2'), ' Zuweisung zurücksetzen'),
                    ),
                ),
            ),
        ),
    );
}

/**
 * Build table header
 */
function buildTableHeader(aufgaben, person_cluster) {
    const searchInput = h('input', {
        id: 'userSearch',
        type: 'text',
        class: 'form-control border-0 bg-white px-1',
        style: 'min-width:0; font-size: 1em; box-shadow: none;',
        placeholder: 'Suchen...',
        autocomplete: 'off',
        onInput: event => searchHandler(event.target.value),
    });

    return h('tr', { class: '' },
        h('th', { class: 'sticky-right p-1 align-bottom z-1000', style: 'position: sticky; left: 0; top: 0; box-shadow: 2px 2px 0 0 #dee2e6;' },
            h('div', { class: 'input-group flex-nowrap gap-0 rounded-pill border shadow-sm bg-white align-items-center', style: 'min-width: 100px;' },
                h('span', { class: 'input-group-text bg-transparent border-0 pe-0', style: 'font-size:1.1em;' },
                    icon('bi-search text-secondary d-none d-md-block'),
                ),
                searchInput,
                h('button', {
                    class: 'btn btn-link text-decoration-none ps-0',
                    type: 'button',
                    tabindex: '-1',
                    'aria-label': 'Suche zurücksetzen',
                    onClick: () => { searchInput.value = ''; searchHandler(''); },
                }, h('i', { class: 'bi bi-x-circle text-danger', style: 'font-size:1.2em;' })),
            ),
        ),
        aufgaben.map(aufgabe => buildAufgabeHeader(aufgabe, person_cluster)),
        h('th', { class: 'p-0 sticky-right with-border-before', style: 'box-shadow: 2px 2px 0 0 #dee2e6;' },
            h('div', { class: 'd-flex gap-1 align-items-center' },
                h('a', { href: `${window.DJANGO_URLS.addAufgabe}?next=${window.DJANGO_URLS.listAufgabenTable}`, class: 'btn px-4', 'data-bs-toggle': 'tooltip', 'data-bs-title': 'Neue Aufgabe erstellen' },
                    icon('bi-plus-circle')),
            ),
        ),
    );
}

/**
 * Build table rows for all users
 */
function buildTableRows(users, aufgaben, user_aufgaben_assigned, user_aufgaben_eligible, today) {
    return users.map(user => buildTableRow(user, aufgaben, user_aufgaben_assigned, user_aufgaben_eligible, today));
}

/**
 * Build a single table row for a user
 */
function buildTableRow(user, aufgaben, user_aufgaben_assigned, user_aufgaben_eligible, today) {
    const userAssigned = user_aufgaben_assigned[user.id] || {};
    const userEligible = user_aufgaben_eligible[user.id] || [];
    const eligibleSet = new Set(userEligible);

    const cells = aufgaben.map((aufgabe) => {
        // Check if user has this aufgabe assigned
        const userAufgabe = userAssigned[aufgabe.id];
        if (userAufgabe) {
            // User has this aufgabe assigned - pass the full object
            return buildTableCell(user, aufgabe, userAufgabe, today);
        } else if (eligibleSet.has(aufgabe.id)) {
            // User is eligible but aufgabe not assigned - pass aufgabe.id as number
            return buildTableCell(user, aufgabe, aufgabe.id, today);
        } else {
            // User is not eligible - pass null
            return buildTableCell(user, aufgabe, null, today);
        }
    });

    const displayName = `${user.first_name || ''} ${user.last_name || user.username || ''}`;
    return h('tr', { class: 'border-bottom', 'data-user-id': user.id, 'data-search-term': displayName },
        h('th', { class: 'p-0 ps-2', style: 'max-width: 20vw; height: 50px; box-shadow: 2px 2px 0 0 #dee2e6;' },
            h('div', { class: 'd-flex gap-1 align-items-center justify-content-between' }, displayName),
        ),
        cells,
        h('td', { class: 'text-center p-0 rounded-4' }),
    );
}

/**
 * Build a single table cell for a user-aufgabe combination
 */
function buildTableCell(user, aufgabe, userAufgabe, today) {
    // If userAufgabe is null, show nothing (not eligible)
    if (userAufgabe === null) {
        return h('td', { class: 'text-center p-0 rounded-4', 'data-aufgabe-col': aufgabe.id },
            h('div', { class: 'p-0 m-0' },
                h('a', { 'data-bs-toggle': 'tooltip', 'data-bs-title': 'Aufgabe nicht für diese Benutzergruppe', style: 'cursor: help;' },
                    icon('bi-x-lg text-danger')),
            ),
        );
    }

    // If userAufgabe is a number (aufgabe.id), show assign button
    if (typeof userAufgabe === 'number') {
        return h('td', { class: 'text-center p-0 rounded-4', 'data-aufgabe-col': aufgabe.id },
            h('div', { class: 'p-0 m-0' },
                h('button', { type: 'button', class: 'btn btn-sm', 'data-tooltip': 'Aufgabe zuweisen', onClick: () => assignTask(String(user.id), String(userAufgabe)) },
                    icon('bi-plus-circle')),
            ),
        );
    }

    // Otherwise, it's a user_aufgabe object
    const ua = userAufgabe.user_aufgabe;

    // Determine background color
    let bgClass = 'bg-dark bg-opacity-10';
    if (ua.erledigt) {
        bgClass = 'bg-success bg-opacity-25';
    } else if (ua.pending) {
        bgClass = 'bg-warning bg-opacity-25';
    } else if (isDateBeforeOrEqual(ua.faellig, today)) {
        bgClass = 'bg-danger bg-opacity-25';
    }

    return h('td', {
        class: `text-center p-0 rounded-4 ${bgClass}`,
        id: `task-table-row-${ua.id}`,
        'data-task-id': ua.id,
        'data-aufgabe-id': aufgabe.id,
        'data-aufgabe-col': aufgabe.id,
        'data-has-file': ua.file ? '1' : '0',
    },
        buildCompletedTemplate(ua, user),
        buildPendingTemplate(ua, user),
        buildUpcomingTemplate(ua, user, today),
    );
}

/**
 * Download button for an uploaded file; the tooltip lists who downloaded it
 */
function buildDownloadButton(ua, extraClass) {
    const downloadedBy = ua.file_downloaded_of_names ?
        `Heruntergeladen von ${ua.file_downloaded_of_names}` :
        'Noch nicht heruntergeladen';
    return h('a', {
        href: buildUrl(window.DJANGO_URLS.downloadAufgabe, ua.id),
        class: `btn btn-sm btn-outline-primary download-btn${extraClass}`,
        target: '_blank',
        'data-bs-toggle': 'tooltip',
        'data-bs-placement': 'top',
        title: downloadedBy,
    }, icon('bi-download'));
}

/**
 * Dropdown entry "Bearbeiten" for a user task
 */
function buildEditItem(ua) {
    return h('li', {},
        h('a', {
            class: 'dropdown-item',
            href: buildUrlWithNext(window.DJANGO_URLS.editUserAufgaben, ua.id, window.DJANGO_URLS.listAufgabenTable),
            onClick: () => saveTableViewState(`#task-table-row-${ua.id}`),
        },
            icon('bi-pencil me-2'), 'Bearbeiten'),
    );
}

/**
 * Dropdown entry that changes the status of a user task
 */
function buildStatusItem(ua, classes, iconClasses, label, pending, erledigt) {
    return h('li', {},
        h('button', { type: 'button', class: `dropdown-item ${classes}`, onClick: () => updateTaskStatus(String(ua.id), pending, erledigt) },
            icon(`${iconClasses} me-2`), label),
    );
}

/**
 * Build completed task template
 */
function buildCompletedTemplate(ua, user) {
    return h('div', { id: `completed-task-template-${ua.id}`, class: !ua.erledigt ? 'd-none' : '' },
        ua.file ? [buildDownloadButton(ua, ' mt-1'), ' '] : null,
        h('div', { class: 'dropdown d-inline' },
            h('button', { class: 'btn btn-sm dropdown-toggle', type: 'button', 'data-bs-toggle': 'dropdown', 'aria-expanded': 'false' },
                h('span', { 'data-tooltip': `Erledigt am ${formatDateFull(ua.erledigt_am)}`, class: 'badge bg-success' }, 'Erledigt'),
            ),
            h('ul', { class: 'dropdown-menu' },
                buildEditItem(ua),
                buildStatusItem(ua, 'text-danger', 'bi-x-lg', 'Als nicht erledigt markieren', false, false),
                buildStatusItem(ua, 'text-warning', 'bi-arrow-counterclockwise', 'Als pending markieren', true, false),
                ua.file ? h('li', {},
                    h('button', {
                        type: 'button',
                        class: 'dropdown-item text-danger',
                        onClick: () => showDeleteTaskModal(String(ua.id), ua.aufgabe_name, ua.file_name, `${user.first_name} ${user.last_name}`),
                    }, icon('bi-trash me-2'), 'Datei löschen'),
                ) : null,
            ),
        ),
    );
}

/**
 * Build pending task template
 */
function buildPendingTemplate(ua, user) {
    return h('div', { id: `pending-task-template-${ua.id}`, class: !ua.pending || ua.erledigt ? 'd-none' : '' },
        ua.file ? [buildDownloadButton(ua, ''), ' '] : null,
        h('div', { class: 'dropdown d-inline task-status-buttons' },
            h('button', { class: 'btn btn-sm dropdown-toggle btn-pending', type: 'button', 'data-bs-toggle': 'dropdown', 'data-user-aufgabe-id': ua.id, 'aria-expanded': 'false' },
                h('span', { id: `pending-badge-${ua.id}`, class: 'badge bg-warning' }, 'Pending'),
            ),
            h('ul', { class: 'dropdown-menu' },
                buildEditItem(ua),
                buildStatusItem(ua, 'text-danger', 'bi-x-lg', 'Als nicht erledigt markieren', false, false),
                buildStatusItem(ua, 'text-success', 'bi-check-lg', 'Als erledigt markieren', false, true),
            ),
        ),
    );
}

/**
 * Build upcoming task template
 */
function buildUpcomingTemplate(ua, user, today) {
    const isDanger = isDateBeforeOrEqual(ua.faellig, today);
    const badgeClass = isDanger ? 'bg-danger' : 'bg-dark';
    const canRemind = ua.mail_notifications && !ua.currently_sending;

    const reminderContent = ua.mail_notifications ? [
        icon('bi-bell-fill me-2'), 'Erinnern',
        ua.last_reminder ? [' ', h('small', { class: 'text-muted last-reminder-date' }, `(Zuletzt ${formatDate(ua.last_reminder)})`)] : null,
    ] : [
        icon('bi-bell-slash-fill me-2'), `${user.first_name} hat Aufgabenerinnerungen deaktiviert`,
    ];

    return h('div', { id: `upcoming-task-template-${ua.id}`, class: ua.erledigt || ua.pending ? 'd-none' : '' },
        h('div', { class: 'dropdown d-inline task-status-buttons' },
            h('button', { class: 'btn btn-sm dropdown-toggle', type: 'button', 'data-bs-toggle': 'dropdown', 'aria-expanded': 'false' },
                h('span', { 'data-tooltip': `Fällig am ${formatDateFull(ua.faellig)}`, class: `badge ${badgeClass}` }, formatDate(ua.faellig)),
            ),
            h('ul', { class: 'dropdown-menu' },
                buildEditItem(ua),
                h('li', {},
                    h('button', {
                        type: 'button',
                        class: `dropdown-item btn-reminder ${!ua.mail_notifications ? 'disabled' : ''}`,
                        disabled: Boolean(ua.currently_sending),
                        onClick: canRemind ? event => sendTaskReminder(event.currentTarget, String(ua.id)) : null,
                    }, reminderContent),
                ),
                buildStatusItem(ua, 'text-warning btn-pending', 'bi-arrow-counterclockwise', 'Als pending markieren', true, false),
                buildStatusItem(ua, 'text-success btn-done', 'bi-check-lg', 'Als erledigt markieren', false, true),
            ),
        ),
    );
}

// Make functions globally available
window.buildTableFromJSON = buildTableFromJSON;
