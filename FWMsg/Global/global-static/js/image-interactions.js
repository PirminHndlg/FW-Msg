/**
 * Image Interactions Handler
 * Handles emoji reactions and comments for images in both gallery and fullscreen modes
 */

function interactionButtonPressed(button) {
    const url = button.getAttribute("data-interaction-url");
    const csrfInput = document.querySelector('input[name="csrfmiddlewaretoken"]');
    const csrfMatch = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    const csrfToken = csrfInput ? csrfInput.value : (csrfMatch ? decodeURIComponent(csrfMatch[1]) : '');
    
    // The view only accepts POST with the CSRF token (changes data)
    fetch(url, {
        method: 'POST',
        headers: { 'X-CSRFToken': csrfToken },
        credentials: 'same-origin',
    })
    .then(response => response.json())
    .then(data => {
        if (data.success) {
            location.reload();
        } else {
            console.error("Error:", data.error);
        }
    })
    .catch(error => {
        console.error("Error:", error);
    });
}

/**
 * Create an element. Text is set via textContent, so it is never parsed as HTML.
 */
function createEl(tag, className = '', text = undefined) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (text !== undefined) el.textContent = text;
    return el;
}

/**
 * Bootstrap spinner shown while the reactions load
 */
function createSpinner() {
    const wrapper = createEl('div', 'text-center py-3');
    const spinner = createEl('div', 'spinner-border text-primary');
    spinner.setAttribute('role', 'status');
    spinner.append(createEl('span', 'visually-hidden', 'Lädt...'));
    wrapper.append(spinner);
    return wrapper;
}

/**
 * Show the reactions modal and load reaction details
 */
function showReactionsModal(bildId) {
    if (!bildId) {
        console.error('Bild ID ist erforderlich');
        return;
    }

    // Show the modal
    const modal = new bootstrap.Modal(document.getElementById('reactionsModal'));
    modal.show();

    // Reset modal body to loading state
    const modalBody = document.getElementById('reactionsModalBody');
    modalBody.replaceChildren(createSpinner());

    // Fetch reaction details
    const url = window.get_reactions_url.replace('0', bildId);
    
    fetch(url)
    .then(response => response.json())
    .then(data => {
        if (data.success) {
            displayReactions(data.reactions);
        } else {
            displayError(data.error || 'Fehler beim Laden der Reaktionen');
        }
    })
    .catch(error => {
        console.error('Error:', error);
        displayError('Netzwerkfehler beim Laden der Reaktionen');
    });
}

/**
 * Display reactions in the modal
 */
function displayReactions(reactions) {
    const modalBody = document.getElementById('reactionsModalBody');
    
    if (Object.keys(reactions).length === 0) {
        const empty = createEl('div', 'text-center text-muted py-5');
        empty.append(
            createEl('i', 'bi bi-emoji-neutral fs-1 mb-3 d-block text-secondary'),
            createEl('h6', 'mb-1', 'Keine Reaktionen vorhanden'),
            createEl('p', 'mb-0 small', 'Sei der Erste, der reagiert!'),
        );
        modalBody.replaceChildren(empty);
        return;
    }

    const list = createEl('div', 'reactions-list');
    
    // Sort emojis by count (descending)
    const sortedEmojis = Object.keys(reactions).sort((a, b) => reactions[b].length - reactions[a].length);
    
    sortedEmojis.forEach((emoji, index) => {
        const users = reactions[emoji];
        if (users.length === 0) return;

        const group = createEl('div', `reaction-group ${index > 0 ? 'border-top pt-3' : ''} mb-3`);

        const header = createEl('div', 'd-flex align-items-center mb-3');
        const emojiCircle = createEl('div', 'emoji-circle d-flex align-items-center justify-content-center me-3');
        emojiCircle.append(createEl('span', 'fs-3', emoji));
        const summary = createEl('div');
        summary.append(
            createEl('h6', 'mb-0', `${users.length} ${users.length === 1 ? 'Person' : 'Personen'}`),
            createEl('small', 'text-muted', `haben mit ${emoji} reagiert`),
        );
        header.append(emojiCircle, summary);

        const usersList = createEl('div', 'users-list ps-1');
        users.forEach((user, userIndex) => {
            const identifier = encodeURIComponent(user.user_identifier);
            const item = createEl('div', `user-item d-flex align-items-center py-2 ${userIndex > 0 ? 'border-top' : ''}`);

            const avatar = createEl('div', 'user-avatar d-flex align-items-center justify-content-center me-3');
            const img = createEl('img', 'rounded-circle');
            img.src = window.get_profil_picture_url.replace('0', identifier);
            img.alt = user.user_name;
            img.style.height = '35px';
            img.style.objectFit = 'cover';
            avatar.append(img);

            const info = createEl('div', 'flex-grow-1');
            const link = createEl('a', 'text-decoration-none text-dark');
            link.href = window.get_profil_url.replace('0', identifier);
            link.append(createEl('span', 'fw-medium', user.user_name));
            info.append(link, createEl('div', 'small text-muted', formatDate(user.date_created)));

            item.append(avatar, info);
            usersList.append(item);
        });

        group.append(header, usersList);
        list.append(group);
    });
    
    modalBody.replaceChildren(list);
}

/**
 * Format date for display
 */
function formatDate(dateString) {
    const date = new Date(dateString);
    const now = new Date();
    const diffTime = Math.abs(now - date);
    const diffHours = Math.round(diffTime / (1000 * 60 * 60));
    const diffDays = Math.ceil(diffTime / (1000 * 60 * 60 * 24));
    console.log(diffDays, diffTime, diffHours);

    console.log(date);
    console.log(now);

    if (diffHours === 0) {
        return 'gerade eben';
    } else if (diffHours === 1) {
        return 'vor 1 Stunde';
    } else if (diffHours < 24) {
        return `vor ${diffHours} Stunden`;
    } else if (diffDays === 1) {
        return 'vor 1 Tag';
    } else if (diffDays < 7) {
        return `vor ${diffDays} Tagen`;
    } else {
        return date.toLocaleDateString('de-DE', { 
            day: '2-digit', 
            month: '2-digit', 
            year: 'numeric' 
        });
    }
}

/**
 * Display error message in the modal
 */
function displayError(message) {
    const modalBody = document.getElementById('reactionsModalBody');
    const wrapper = createEl('div', 'text-center py-5');
    const reloadButton = createEl('button', 'btn btn-outline-primary btn-sm');
    reloadButton.type = 'button';
    reloadButton.append(createEl('i', 'bi bi-arrow-clockwise me-1'), 'Seite neu laden');
    reloadButton.addEventListener('click', () => location.reload());
    wrapper.append(
        createEl('i', 'bi bi-exclamation-triangle fs-1 mb-3 d-block text-warning'),
        createEl('h6', 'mb-2 text-danger', 'Fehler beim Laden'),
        createEl('p', 'mb-3 text-muted', message),
        reloadButton,
    );
    modalBody.replaceChildren(wrapper);
}
