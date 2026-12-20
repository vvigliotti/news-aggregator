/* SpaceHeadlines upcoming events — independent of the headlines updater. */
(() => {
  'use strict';

  const grid = document.querySelector('.intelligence-grid');
  if (!grid || grid.querySelector('.events-panel')) return;

  function element(tag, className, content) {
    const el = document.createElement(tag);
    if (className) el.className = className;
    if (content !== undefined) el.textContent = content;
    return el;
  }

  function safeURL(value) {
    try {
      const url = new URL(value);
      return url.protocol === 'https:' && !url.username && !url.password ? url.href : null;
    } catch (_) { return null; }
  }

  function link(text, href, className) {
    const el = element('a', className, text);
    el.href = href;
    el.target = '_blank';
    el.rel = 'noopener noreferrer';
    return el;
  }

  function parseDate(value) {
    if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return null;
    const d = new Date(value + 'T00:00:00Z');
    return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === value ? d : null;
  }

  const dateFormat = new Intl.DateTimeFormat('en-US', {
    month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC'
  });
  const monthFormat = new Intl.DateTimeFormat('en-US', { month: 'short', timeZone: 'UTC' });

  function dateLabel(start, end) {
    if (!end || end.getTime() === start.getTime()) return dateFormat.format(start);
    return dateFormat.format(start) + ' – ' + dateFormat.format(end);
  }

  const panel = element('div', 'intel-panel events-panel');
  panel.hidden = true;
  const header = element('div', 'intel-header');
  header.append(element('h2', '', 'Upcoming Space Events'));
  const body = element('div', 'events-list');
  const status = element('div', 'intel-credit', 'Loading event listings…');
  status.setAttribute('role', 'status');
  panel.append(header, body, status);
  grid.append(panel);

  function render(snapshot) {
    if (snapshot.version !== 1 || !Array.isArray(snapshot.events)) {
      throw new Error('Unexpected event data');
    }
    const today = new Date().toISOString().slice(0, 10);
    const rows = snapshot.events.map(event => {
      const start = parseDate(event.start_date);
      const end = event.end_date ? parseDate(event.end_date) : null;
      const url = safeURL(event.url);
      if (!start || !url || typeof event.title !== 'string' || !event.title.trim() ||
          (event.end_date && (!end || end < start))) {
        throw new Error('Invalid event listing');
      }
      return { event, start, end, url };
    }).filter(({ event }) => (event.end_date || event.start_date) >= today)
      .sort((a, b) => a.start - b.start || a.event.title.localeCompare(b.event.title));

    const fragment = document.createDocumentFragment();
    for (const { event, start, end, url } of rows) {
      const row = element('div', 'intel-row launch-row event-row');
      const tile = element('div', 'launch-date event-date');
      tile.setAttribute('aria-hidden', 'true');
      tile.append(element('span', '', monthFormat.format(start)),
                  element('strong', '', String(start.getUTCDate())));
      const details = element('div', 'intel-details');
      details.append(link(event.title, url, 'intel-title'));
      details.append(element('div', 'intel-meta', dateLabel(start, end)));
      details.append(element('div', 'intel-meta', event.location || 'Location not listed'));
      if (event.organizations) {
        details.append(element('div', 'intel-meta', 'Government organizations: ' + event.organizations));
      }
      details.append(link('Event information / registration ↗', url, 'event-info-link'));
      const sourceNames = [...new Set((Array.isArray(event.sources) ? event.sources : [])
        .map(source => source.name).filter(name => typeof name === 'string' && name))];
      if (sourceNames.length || event.source) {
        details.append(element('div', 'event-source intel-meta',
          'Listed by: ' + (sourceNames.length ? sourceNames.join(' · ') : event.source)));
      }
      row.append(tile, details);
      fragment.append(row);
    }
    if (!rows.length) fragment.append(element('p', 'intel-meta', 'No upcoming events currently listed.'));
    body.replaceChildren(fragment);

    const generated = new Date(snapshot.generated_at);
    const refreshed = Number.isNaN(generated.getTime()) ? 'Unknown' :
      new Intl.DateTimeFormat('en-US', {dateStyle: 'medium', timeStyle: 'short'}).format(generated);
    status.textContent = rows.length + ' upcoming events · Last checked: ' + refreshed;
    const sources = snapshot.source_state || {};
    const incomplete = Object.values(sources).some(source => source.status !== 'ok');
    if (incomplete) {
      status.append(element('div', '', 'Some sources were unavailable; previously verified listings are retained where possible.'));
    }
    if (!Number.isNaN(generated.getTime()) && Date.now() - generated.getTime() > 48 * 60 * 60 * 1000) {
      status.append(element('div', '', 'Event data is more than 48 hours old. Verify details with the organizer.'));
    }
  }

  let loading = false;
  let loaded = false;
  async function loadEvents() {
    if (loading || loaded) return;
    loading = true;
    status.textContent = 'Loading event listings…';
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const response = await fetch('/events/upcoming.json', { cache: 'no-cache', signal: controller.signal });
      if (!response.ok) throw new Error('Event data unavailable');
      render(await response.json());
      loaded = true;
    } catch (_) {
      status.textContent = 'Event listings are temporarily unavailable.';
      const retry = element('button', 'event-retry', 'Try again');
      retry.type = 'button';
      retry.addEventListener('click', loadEvents);
      status.append(document.createTextNode(' '), retry);
    } finally {
      clearTimeout(timeout);
      loading = false;
    }
  }

  // Use the existing dashboard controller; fetch only when this panel is opened.
  const observer = new MutationObserver(() => {
    if (!panel.hidden) loadEvents();
  });
  observer.observe(panel, { attributes: true, attributeFilter: ['hidden'] });
})();
