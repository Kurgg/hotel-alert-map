const state = {
  map: null,
  markersLayer: null,
  drawnItems: null,
  selectedBounds: null,
  lastEventTimestamp: null,
};

const els = {
  watchName: document.getElementById('watchName'),
  locationQuery: document.getElementById('locationQuery'),
  goToLocationButton: document.getElementById('goToLocationButton'),
  checkInDate: document.getElementById('checkInDate'),
  checkOutDate: document.getElementById('checkOutDate'),
  currency: document.getElementById('currency'),
  adults: document.getElementById('adults'),
  children: document.getElementById('children'),
  minPrice: document.getElementById('minPrice'),
  maxPrice: document.getElementById('maxPrice'),
  gl: document.getElementById('gl'),
  hl: document.getElementById('hl'),
  pollSeconds: document.getElementById('pollSeconds'),
  sortBy: document.getElementById('sortBy'),
  useVisibleMap: document.getElementById('useVisibleMap'),
  freeCancellation: document.getElementById('freeCancellation'),
  noCache: document.getElementById('noCache'),
  emailTarget: document.getElementById('emailTarget'),
  webhookUrl: document.getElementById('webhookUrl'),
  searchButton: document.getElementById('searchButton'),
  saveWatchButton: document.getElementById('saveWatchButton'),
  requestNotificationButton: document.getElementById('requestNotificationButton'),
  healthButton: document.getElementById('healthButton'),
  boundsLabel: document.getElementById('boundsLabel'),
  resultsGrid: document.getElementById('resultsGrid'),
  resultsMeta: document.getElementById('resultsMeta'),
  watchesList: document.getElementById('watchesList'),
  eventsList: document.getElementById('eventsList'),
  toastContainer: document.getElementById('toastContainer'),
};

function pad(n) {
  return String(n).padStart(2, '0');
}

function initDefaultDates() {
  const today = new Date();
  const tomorrow = new Date(today);
  tomorrow.setDate(today.getDate() + 1);
  const dayAfter = new Date(today);
  dayAfter.setDate(today.getDate() + 2);
  els.checkInDate.value = `${tomorrow.getFullYear()}-${pad(tomorrow.getMonth() + 1)}-${pad(tomorrow.getDate())}`;
  els.checkOutDate.value = `${dayAfter.getFullYear()}-${pad(dayAfter.getMonth() + 1)}-${pad(dayAfter.getDate())}`;
}

function toast(title, message, tone = 'default') {
  const node = document.createElement('div');
  node.className = 'toast';
  if (tone === 'error') {
    node.style.borderColor = 'rgba(251, 113, 133, 0.25)';
  }
  node.innerHTML = `<strong>${escapeHtml(title)}</strong><p>${escapeHtml(message)}</p>`;
  els.toastContainer.appendChild(node);
  setTimeout(() => node.remove(), 5200);
}

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(data.error || 'Request failed');
  }
  return data;
}

function initMap() {
  state.map = L.map('map', {
    zoomControl: true,
  }).setView([59.437, 24.7536], 13);

  L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19,
    attribution: '&copy; OpenStreetMap contributors',
  }).addTo(state.map);

  state.markersLayer = L.layerGroup().addTo(state.map);
  state.drawnItems = new L.FeatureGroup().addTo(state.map);

  const drawControl = new L.Control.Draw({
    draw: {
      polyline: false,
      polygon: false,
      circle: false,
      marker: false,
      circlemarker: false,
      rectangle: {
        shapeOptions: {
          color: '#6ee7ff',
          weight: 2,
        },
      },
    },
    edit: {
      featureGroup: state.drawnItems,
      remove: true,
    },
  });
  state.map.addControl(drawControl);

  state.map.on(L.Draw.Event.CREATED, (event) => {
    state.drawnItems.clearLayers();
    state.drawnItems.addLayer(event.layer);
    updateSelectedBounds(event.layer.getBounds());
  });

  state.map.on(L.Draw.Event.EDITED, (event) => {
    let latestBounds = null;
    event.layers.eachLayer((layer) => {
      latestBounds = layer.getBounds();
    });
    updateSelectedBounds(latestBounds);
  });

  state.map.on(L.Draw.Event.DELETED, () => {
    state.selectedBounds = null;
    els.boundsLabel.textContent = els.useVisibleMap.checked
      ? 'No rectangle selected — visible map bounds will be used'
      : 'No custom area selected';
  });
}

function updateSelectedBounds(bounds) {
  if (!bounds) {
    state.selectedBounds = null;
    els.boundsLabel.textContent = 'No custom area selected';
    return;
  }

  state.selectedBounds = {
    south: bounds.getSouth(),
    west: bounds.getWest(),
    north: bounds.getNorth(),
    east: bounds.getEast(),
  };

  els.boundsLabel.textContent = `Selected rectangle: ${state.selectedBounds.south.toFixed(4)}, ${state.selectedBounds.west.toFixed(4)} → ${state.selectedBounds.north.toFixed(4)}, ${state.selectedBounds.east.toFixed(4)}`;
}

function getEffectiveBounds() {
  if (state.selectedBounds) {
    return state.selectedBounds;
  }
  if (els.useVisibleMap.checked) {
    const bounds = state.map.getBounds();
    return {
      south: bounds.getSouth(),
      west: bounds.getWest(),
      north: bounds.getNorth(),
      east: bounds.getEast(),
    };
  }
  return null;
}

function buildCriteria() {
  return {
    query: els.locationQuery.value.trim(),
    check_in_date: els.checkInDate.value,
    check_out_date: els.checkOutDate.value,
    adults: Number(els.adults.value || 2),
    children: Number(els.children.value || 0),
    currency: els.currency.value.trim().toUpperCase() || 'EUR',
    gl: els.gl.value.trim().toLowerCase() || 'ee',
    hl: els.hl.value.trim().toLowerCase() || 'en',
    sort_by: Number(els.sortBy.value || 3),
    min_price: els.minPrice.value ? Number(els.minPrice.value) : null,
    max_price: els.maxPrice.value ? Number(els.maxPrice.value) : null,
    free_cancellation: els.freeCancellation.checked || undefined,
    no_cache: els.noCache.checked,
    bounds: getEffectiveBounds(),
  };
}

function renderResults(results) {
  state.markersLayer.clearLayers();
  if (!results.length) {
    els.resultsMeta.textContent = '0 matches';
    els.resultsGrid.className = 'results-grid empty-state';
    els.resultsGrid.textContent = 'No hotels matched your current area and price rules.';
    return;
  }

  els.resultsMeta.textContent = `${results.length} matches`;
  els.resultsGrid.className = 'results-grid';
  els.resultsGrid.innerHTML = results
    .map((item) => {
      const nightly = item.nightly_price_text || (item.nightly_price != null ? `${item.nightly_price}` : 'Unknown');
      const total = item.total_price_text || '—';
      const amenityPills = (item.amenities || []).slice(0, 4).map((a) => `<span class="amenity-pill">${escapeHtml(a)}</span>`).join('');
      const badge = item.free_cancellation ? '<span class="badge">Free cancellation</span>' : '';
      return `
        <article class="result-card">
          <img src="${escapeHtml(item.thumbnail || 'https://placehold.co/640x480/10182c/e5eefc?text=Hotel')}" alt="${escapeHtml(item.name)}" />
          <div class="result-content">
            <div class="result-head">
              <div>
                <h3>${escapeHtml(item.name)}</h3>
                <div class="meta-row">
                  ${item.hotel_class ? `<span class="meta-pill">${item.hotel_class}-star</span>` : ''}
                  ${item.rating ? `<span class="meta-pill">Rating ${item.rating}</span>` : ''}
                  ${item.reviews ? `<span class="meta-pill">${item.reviews} reviews</span>` : ''}
                </div>
              </div>
              ${badge}
            </div>
            <div class="price-row"><strong>${escapeHtml(nightly)}</strong><span>nightly</span><span>Total: ${escapeHtml(total)}</span></div>
            <p>${escapeHtml(item.description || 'No description returned by SerpApi.')}</p>
            <div class="amenities-row">${amenityPills}</div>
            <div class="result-actions">
              ${item.link ? `<a href="${escapeHtml(item.link)}" target="_blank" rel="noreferrer">Open source offer</a>` : ''}
              <button type="button" onclick="focusHotel(${Number(item.latitude || 0)}, ${Number(item.longitude || 0)}, '${escapeHtml(item.name)}')">Show on map</button>
            </div>
          </div>
        </article>
      `;
    })
    .join('');

  const bounds = [];
  results.forEach((item) => {
    if (item.latitude == null || item.longitude == null) return;
    const marker = L.marker([item.latitude, item.longitude]).bindPopup(`
      <strong>${escapeHtml(item.name)}</strong><br>
      ${escapeHtml(item.nightly_price_text || 'Unknown price')} per night
    `);
    marker.addTo(state.markersLayer);
    bounds.push([item.latitude, item.longitude]);
  });

  if (bounds.length) {
    state.map.fitBounds(bounds, { padding: [32, 32] });
  }
}

window.focusHotel = function focusHotel(lat, lng, name) {
  if (!lat || !lng) return;
  state.map.flyTo([lat, lng], 15, { duration: 0.8 });
  toast('Map focused', name);
};

async function runSearch() {
  const criteria = buildCriteria();
  if (!criteria.query) {
    toast('Missing query', 'Enter a location query first.', 'error');
    return;
  }
  els.searchButton.disabled = true;
  els.searchButton.textContent = 'Searching…';
  try {
    const data = await api('/api/search', {
      method: 'POST',
      body: JSON.stringify(criteria),
    });
    renderResults(data.results || []);
    toast('Search complete', `${data.count} matching hotels found.`);
  } catch (error) {
    toast('Search failed', error.message, 'error');
  } finally {
    els.searchButton.disabled = false;
    els.searchButton.textContent = 'Search now';
  }
}

async function geocodeLocation() {
  const query = els.locationQuery.value.trim();
  if (!query) {
    toast('Missing location', 'Enter a place or hotel area to move the map.', 'error');
    return;
  }
  els.goToLocationButton.disabled = true;
  try {
    const data = await api('/api/geocode', {
      method: 'POST',
      body: JSON.stringify({ query }),
    });
    const first = data.results?.[0];
    if (!first) {
      toast('No match', 'Could not geocode that place.', 'error');
      return;
    }
    if (first.boundingbox?.length === 4) {
      const bounds = L.latLngBounds(
        [first.boundingbox[0], first.boundingbox[2]],
        [first.boundingbox[1], first.boundingbox[3]],
      );
      state.map.fitBounds(bounds, { padding: [24, 24] });
    } else {
      state.map.flyTo([first.lat, first.lon], 13, { duration: 0.8 });
    }
    toast('Map updated', first.display_name);
  } catch (error) {
    toast('Geocoding failed', error.message, 'error');
  } finally {
    els.goToLocationButton.disabled = false;
  }
}

async function loadWatches() {
  try {
    const data = await api('/api/watches');
    const watches = data.watches || [];
    if (!watches.length) {
      els.watchesList.className = 'stack-list empty-state';
      els.watchesList.textContent = 'No watches saved yet.';
      return;
    }
    els.watchesList.className = 'stack-list';
    els.watchesList.innerHTML = watches.map((watch) => {
      const priceText = `${watch.criteria.min_price ?? '0'} → ${watch.criteria.max_price ?? '∞'} ${watch.criteria.currency || 'EUR'}`;
      return `
        <article class="watch-card">
          <h3>${escapeHtml(watch.name)}</h3>
          <div class="watch-meta">
            <span>${escapeHtml(watch.criteria.query)}</span>
            <span>${escapeHtml(priceText)}</span>
            <span>${watch.last_checked_at ? `Last checked ${new Date(watch.last_checked_at).toLocaleString()}` : 'Not checked yet'}</span>
          </div>
          <div class="watch-actions">
            <span class="badge">${escapeHtml(watch.status)}</span>
            <button type="button" data-watch-delete="${escapeHtml(watch.id)}">Delete</button>
          </div>
        </article>
      `;
    }).join('');

    els.watchesList.querySelectorAll('[data-watch-delete]').forEach((button) => {
      button.addEventListener('click', async () => {
        const id = button.getAttribute('data-watch-delete');
        try {
          await api(`/api/watches/${id}`, { method: 'DELETE' });
          toast('Watch removed', 'Saved watch deleted.');
          await loadWatches();
        } catch (error) {
          toast('Delete failed', error.message, 'error');
        }
      });
    });
  } catch (error) {
    toast('Load watches failed', error.message, 'error');
  }
}

async function saveWatch() {
  const criteria = buildCriteria();
  if (!criteria.query) {
    toast('Missing query', 'Enter a location query first.', 'error');
    return;
  }
  const payload = {
    name: els.watchName.value.trim() || `${criteria.query} under ${criteria.max_price ?? '∞'} ${criteria.currency}`,
    criteria,
    notifications: {
      email: els.emailTarget.value.trim(),
      webhook_url: els.webhookUrl.value.trim(),
      browser: true,
      poll_seconds: Number(els.pollSeconds.value || 60),
    },
  };
  els.saveWatchButton.disabled = true;
  els.saveWatchButton.textContent = 'Saving…';
  try {
    await api('/api/watches', {
      method: 'POST',
      body: JSON.stringify(payload),
    });
    toast('Watch saved', 'Server-side polling is now active.');
    await loadWatches();
  } catch (error) {
    toast('Save failed', error.message, 'error');
  } finally {
    els.saveWatchButton.disabled = false;
    els.saveWatchButton.textContent = 'Save watch';
  }
}

async function loadEvents() {
  try {
    const suffix = state.lastEventTimestamp ? `?after=${encodeURIComponent(state.lastEventTimestamp)}` : '';
    const data = await api(`/api/events${suffix}`);
    const events = data.events || [];
    if (!events.length) return;

    state.lastEventTimestamp = events[events.length - 1].created_at;

    if (els.eventsList.classList.contains('empty-state')) {
      els.eventsList.className = 'stack-list';
      els.eventsList.innerHTML = '';
    }

    events.reverse().forEach((event) => {
      const card = document.createElement('article');
      card.className = 'event-card';
      card.innerHTML = `
        <h3>${escapeHtml(event.message)}</h3>
        <div class="event-meta">
          <span>${escapeHtml(event.event_type)}</span>
          <span>${new Date(event.created_at).toLocaleString()}</span>
        </div>
      `;
      els.eventsList.prepend(card);

      toast('Alert event', event.message, event.event_type === 'error' ? 'error' : 'default');
      if (event.event_type !== 'error' && 'Notification' in window && Notification.permission === 'granted') {
        new Notification('Hotel Alert Map', { body: event.message });
      }
    });
  } catch (error) {
    console.error(error);
  }
}

async function connectionCheck() {
  try {
    const data = await api('/api/health');
    toast(
      'Backend reachable',
      data.serpapi_configured
        ? `SerpApi key is configured. Poll loop: ${data.poll_loop_seconds}s.`
        : 'Flask is up, but SERPAPI_API_KEY is not set.',
      data.serpapi_configured ? 'default' : 'error',
    );
  } catch (error) {
    toast('Health check failed', error.message, 'error');
  }
}

async function requestBrowserNotifications() {
  if (!('Notification' in window)) {
    toast('Unsupported', 'This browser does not support notifications.', 'error');
    return;
  }
  const permission = await Notification.requestPermission();
  toast('Notification permission', `Browser returned: ${permission}.`);
}

function bindEvents() {
  els.searchButton.addEventListener('click', runSearch);
  els.goToLocationButton.addEventListener('click', geocodeLocation);
  els.saveWatchButton.addEventListener('click', saveWatch);
  els.requestNotificationButton.addEventListener('click', requestBrowserNotifications);
  els.healthButton.addEventListener('click', connectionCheck);
}

async function bootstrap() {
  initDefaultDates();
  initMap();
  bindEvents();
  await loadWatches();
  await loadEvents();
  setInterval(loadEvents, 15000);
}

bootstrap();
