/* novelcast/static/js/notifications.js */

const activeNotifications = new Map();
const dismissedNotificationIds = new Set();
let isIntentionalClose = false;

function isStoryOperationJob(jobId) {
    return jobId?.startsWith('download-') || /^update-\d+-/.test(jobId || '');
}

function storyOperationNotificationId(jobId) {
    if (jobId?.startsWith('download-')) return `download-${jobId}`;
    const updateMatch = /^update-(\d+)-/.exec(jobId || '');
    return updateMatch ? `sync-${updateMatch[1]}` : jobId;
}

function storyOperationJobMessage(payload) {
    const operation = payload.job_id.startsWith('download-') ? 'Adding' : 'Updating';
    const labelTitle = new RegExp(`^${operation} ['"](.+?)['"]$`).exec(payload.label || '');
    const progressTitle = new RegExp(`^${operation} ['"](.+?)['"](?:…|\\.\\.\\.)?$`).exec(payload.message || '');
    const title = labelTitle?.[1] || progressTitle?.[1];

    if (title) {
        const progressMatchesTitle = progressTitle?.[1] === title;
        const after = progressMatchesTitle
            ? payload.message.endsWith('…') || payload.message.endsWith('...')
                ? '…'
                : ''
            : payload.message && payload.message !== payload.label
              ? `: ${payload.message}`
              : '…';
        return storyMessage(`${operation} `, title, after);
    }

    return payload.message || payload.label || `${operation} story…`;
}

function ensureNotificationContainer() {
    let container = document.getElementById('notification-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'notification-container';
        container.className = 'notification-container';
        document.body.appendChild(container);
    }
    return container;
}

function createNotificationContent(message) {
    return `
        <div class="notification-body">
            <div class="notification-content"></div>
        </div>
        <button type="button" class="notification-close" aria-label="Dismiss notification">✕</button>
    `;
}

function setNotificationMessage(element, message) {
    element.replaceChildren();

    if (typeof message === 'string') {
        element.textContent = message;
        return;
    }

    element.append(document.createTextNode(message.before));
    const emphasis = document.createElement('strong');
    emphasis.textContent = message.emphasis;
    element.append(emphasis, document.createTextNode(message.after));
}

function storyMessage(before, title, after = '') {
    return { before, emphasis: title, after };
}

function setNotificationProgress(notification, progress, indeterminate = false) {
    let progressWrapper = notification.querySelector('.notification-progress');
    if (!progressWrapper) {
        const wrapper = document.createElement('div');
        wrapper.className = 'notification-progress';

        const bar = document.createElement('div');
        bar.className = 'notification-progress-bar';
        wrapper.appendChild(bar);

        const body = notification.querySelector('.notification-body');
        body.appendChild(wrapper);
        progressWrapper = wrapper;
    }

    const bar = progressWrapper.querySelector('.notification-progress-bar');
    if (indeterminate) {
        bar.classList.add('indeterminate');
        bar.style.width = '50%';
    } else {
        bar.classList.remove('indeterminate');
        bar.style.width = `${Math.min(Math.max(progress, 0), 100)}%`;
    }
}

function removeNotification(notification, id, dismissed = false) {
    if (!notification) return;
    if (notification.dismissTimeout) {
        clearTimeout(notification.dismissTimeout);
    }
    notification.remove();
    if (id) {
        activeNotifications.delete(id);
        if (dismissed) {
            dismissedNotificationIds.add(id);
        }
    }
}

function showNotification(message, type = 'info', timeout = 7000, options = {}) {
    const container = ensureNotificationContainer();
    const id = options.id;

    if (id && options.resetDismissal) {
        dismissedNotificationIds.delete(id);
    }
    if (id && dismissedNotificationIds.has(id) && options.persistent) {
        return null;
    }
    if (id && !options.persistent) {
        dismissedNotificationIds.delete(id);
    }

    let notif = id ? activeNotifications.get(id) : null;

    if (notif) {
        notif.className = `notification ${type}`;
        setNotificationMessage(notif.querySelector('.notification-content'), message);

        if (options.progress != null || options.indeterminate) {
            setNotificationProgress(notif, options.progress ?? 0, !!options.indeterminate);
        }

        if (notif.dismissTimeout) {
            clearTimeout(notif.dismissTimeout);
            notif.dismissTimeout = null;
        }

        if (timeout > 0) {
            notif.dismissTimeout = setTimeout(() => removeNotification(notif, id), timeout);
        }

        return notif;
    }

    notif = document.createElement('div');
    notif.className = `notification ${type}`;
    notif.innerHTML = createNotificationContent(message);
    setNotificationMessage(notif.querySelector('.notification-content'), message);

    const closeButton = notif.querySelector('.notification-close');
    closeButton.onclick = () => removeNotification(notif, id, true);

    container.appendChild(notif);
    if (id) {
        activeNotifications.set(id, notif);
    }

    if (options.progress != null || options.indeterminate) {
        setNotificationProgress(notif, options.progress ?? 0, !!options.indeterminate);
    }

    if (timeout > 0) {
        notif.dismissTimeout = setTimeout(() => removeNotification(notif, id), timeout);
    }

    return notif;
}

function buildNotification(payload) {
    const eventType = payload.type;
    payload = { ...(payload.payload || payload), type: eventType };

    switch (payload.type) {
        case 'job:start':
            if (isStoryOperationJob(payload.job_id)) {
                return {
                    message: storyOperationJobMessage(payload),
                    type: 'info',
                    timeout: 0,
                    options: {
                        id: storyOperationNotificationId(payload.job_id),
                        persistent: true,
                        indeterminate: true,
                        resetDismissal: true,
                    },
                };
            }
            return {
                message: payload.label,
                type: 'info',
                timeout: 0,
                options: {
                    id: payload.job_id,
                    persistent: true,
                    indeterminate: true,
                    resetDismissal: true,
                },
            };
        case 'job:progress':
            if (isStoryOperationJob(payload.job_id)) {
                const completed = payload.progress === 100;
                return {
                    message: storyOperationJobMessage(payload),
                    type: completed ? 'success' : 'info',
                    timeout: completed ? 5000 : 0,
                    options: {
                        id: storyOperationNotificationId(payload.job_id),
                        persistent: !completed,
                        progress: payload.progress,
                        indeterminate: !completed && payload.progress == null,
                    },
                };
            }
            return {
                message: payload.message,
                type: 'info',
                timeout: 0,
                options: {
                    id: payload.job_id,
                    persistent: true,
                    progress: payload.progress ?? null,
                    indeterminate: payload.progress == null,
                },
            };
        case 'job:done':
            if (isStoryOperationJob(payload.job_id)) return null;
            return {
                message: `${payload.label} complete`,
                type: 'success',
                timeout: 5000,
                options: { id: payload.job_id },
            };
        case 'job:error':
            if (isStoryOperationJob(payload.job_id)) {
                return {
                    message: `${payload.label || 'Story operation'} failed: ${payload.error || 'unknown error'}`,
                    type: 'error',
                    timeout: 0,
                    options: {
                        id: storyOperationNotificationId(payload.job_id),
                        persistent: true,
                    },
                };
            }
            return {
                message: `${payload.label} failed: ${payload.error || 'unknown error'}`,
                type: 'error',
                timeout: 0,
                options: { id: payload.job_id },
            };
        case 'download_started':
            return {
                message: `Downloading: ${payload.source_url}`,
                type: 'info',
                timeout: 0,
                options: {
                    id: `download-${payload.download_id}`,
                    persistent: true,
                    progress: 0,
                    resetDismissal: true,
                },
            };
        case 'download_progress':
            return {
                message: `Downloading: ${payload.source_url || 'story'}`,
                type: 'info',
                timeout: 0,
                options: {
                    id: `download-${payload.download_id}`,
                    persistent: true,
                    progress: payload.progress,
                    indeterminate: payload.indeterminate !== false,
                },
            };
        case 'download_finished':
            return {
                message: 'Downloading completed',
                type: 'success',
                timeout: 5000,
                options: {
                    id: `download-${payload.download_id}`,
                    progress: 100,
                },
            };
        case 'download_failed':
            return {
                message: `Download failed: ${payload.error || 'Unknown error'}`,
                type: 'error',
                timeout: 8000,
                options: {
                    id: `download-${payload.download_id}`,
                },
            };
        case 'sync_run_started':
            if (payload.story_ids?.length === 1) return null;
            return {
                message: `Sync started for ${payload.stories || 0} stories.`,
                type: 'info',
                timeout: 7000,
            };
        case 'sync_story_started':
            return {
                message: storyMessage('Syncing ', payload.title || payload.story_id, '.'),
                type: 'info',
                timeout: 0,
                options: {
                    id: `sync-${payload.story_id}`,
                    persistent: true,
                    progress: 0,
                    resetDismissal: true,
                },
            };
        case 'update_story_started':
            return {
                message: storyMessage('Updating ', payload.title || payload.story_id, '.'),
                type: 'info',
                timeout: 0,
                options: {
                    id: `sync-${payload.story_id}`,
                    persistent: true,
                    progress: 0,
                    resetDismissal: true,
                },
            };
        case 'update_download_progress':
            return {
                message: payload.message
                    ? storyMessage('Updating ', payload.title || payload.story_id, `: ${payload.message}`)
                    : storyMessage('Updating ', payload.title || payload.story_id, '…'),
                type: 'info',
                timeout: 0,
                options: {
                    id: `sync-${payload.story_id}`,
                    persistent: true,
                    progress: payload.progress,
                    indeterminate: payload.indeterminate !== false,
                },
            };
        case 'update_progress':
        case 'update_finished':
            return null;
        case 'sync_no_changes':
            return {
                message: `No library updates found.`,
                type: 'info',
                timeout: 7000,
                options: payload.story_ids?.length === 1 ? { id: `sync-${payload.story_ids[0]}` } : {},
            };
        case 'sync_progress':
            return {
                message: storyMessage(
                    'Syncing ',
                    payload.title || payload.story_id,
                    `: ${payload.new_chapters} new chapter${payload.new_chapters === 1 ? '' : 's'}.`
                ),
                type: 'info',
                timeout: 0,
                options: {
                    id: `sync-${payload.story_id}`,
                    persistent: true,
                },
            };
        case 'sync_story_updated':
            return {
                message: storyMessage(
                    'Updated ',
                    payload.title || payload.story_id,
                    `: ${payload.new_chapters} new chapter${payload.new_chapters === 1 ? '' : 's'}.`
                ),
                type: 'success',
                timeout: 5000,
                options: {
                    id: `sync-${payload.story_id}`,
                    progress: 100,
                },
            };
        case 'sync_story_no_changes':
            return {
                message: storyMessage('No updates for ', payload.title || payload.story_id, '.'),
                type: 'info',
                timeout: 4000,
                options: {
                    id: `sync-${payload.story_id}`,
                    progress: 100,
                },
            };
        case 'sync_story_failed':
            return {
                message: storyMessage('Failed to check ', payload.title || payload.story_id, '.'),
                type: 'error',
                timeout: 6000,
                options: {
                    id: `sync-${payload.story_id}`,
                },
            };
        case 'sync_finished':
            if (payload.story_ids?.length === 1) {
                if (payload.failed_stories) return null;
                return {
                    message: payload.new_chapters
                        ? storyMessage(
                              'Updated ',
                              payload.story_title || 'story',
                              `: ${payload.new_chapters} new chapter${payload.new_chapters === 1 ? '' : 's'}.`
                          )
                        : storyMessage('No updates for ', payload.story_title || 'this story', '.'),
                    type: payload.new_chapters ? 'success' : 'info',
                    timeout: 5000,
                    options: { id: `sync-${payload.story_ids[0]}`, progress: 100 },
                };
            }
            return {
                message: payload.new_chapters
                    ? `Sync complete: ${payload.stories_updated} of ${payload.stories_checked} stories had updates (${payload.new_chapters} new chapters).`
                    : `Sync complete: checked ${payload.stories_checked} stories, no new chapters.`,
                type: payload.new_chapters ? 'success' : 'info',
                timeout: 6000,
                options: {
                    id: 'sync-summary',
                },
            };
        case 'story_updated':
            return {
                message: 'Story metadata updated.',
                type: 'success',
                timeout: 4000,
            };
        case 'story_added':
            return null;
        default:
            return {
                message: 'Background update received.',
                type: 'info',
                timeout: 7000,
            };
    }
}

function getWebSocketHost() {
    return window.NOVELCAST_API_HOST || window.location.host;
}

function createWebSocketUrl() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    return `${protocol}//${getWebSocketHost()}/ws/notifications`;
}

function initNotificationSocket() {
    if (!window.WebSocket) {
        showNotification('WebSockets are not supported by this browser.', 'warning');
        return;
    }

    isIntentionalClose = false;
    const url = createWebSocketUrl();
    const socket = new WebSocket(url);

    socket.addEventListener('message', (event) => {
        try {
            const payload = JSON.parse(event.data);
            window.dispatchEvent(new CustomEvent('novelcast:notification', { detail: payload }));
            const notification = buildNotification(payload);
            if (!notification) return;
            showNotification(notification.message, notification.type, notification.timeout, notification.options);
        } catch (error) {
            console.error('Notification parse error:', error, event.data);
        }
    });

    socket.addEventListener('close', () => {
        if (isIntentionalClose) return;
        setTimeout(initNotificationSocket, 2000);
    });

    socket.addEventListener('error', () => {
        // errors are always followed by close — let close handle reconnect
    });

    window.addEventListener(
        'beforeunload',
        () => {
            isIntentionalClose = true;
            socket.close();
        },
        { once: true }
    );
}

window.addEventListener('DOMContentLoaded', initNotificationSocket);
