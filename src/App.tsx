import {
  ArrowLeft,
  ChevronRight,
  Database,
  ExternalLink,
  FileJson,
  Filter,
  Globe2,
  ImagePlus,
  MapPin,
  Menu,
  Pencil,
  ShieldCheck,
  UserRound,
  X,
} from 'lucide-react';
import { DivIcon } from 'leaflet';
import { useEffect, useMemo, useState } from 'react';
import {
  MapContainer,
  Marker,
  Popup,
  TileLayer,
  useMap,
  useMapEvents,
} from 'react-leaflet';
import { Button } from '@/components/ui/button';
import { AdminPanel } from './AdminPanel';
import { SuggestForm } from './SuggestForm';
import { ImageDownload } from './ImageDownload';
import { CitationPanel } from './CitationPanel';
import { MetricOverlay, MqiSection, RecordBadges, hasMetric } from './MqiPanel';
import rawRecords from './data/records.json';
import rawSuggestions from './data/suggestions.json';
import rawExcluded from './data/excluded.json';
import type { MasonryRecord, ReviewStatus, Suggestion } from './types';
import { TAGS } from './vocabulary';

const records = rawRecords as unknown as MasonryRecord[];
const suggestions = rawSuggestions as unknown as Suggestion[];
const excluded = rawExcluded as string[];
const BASE = import.meta.env.BASE_URL;

// Il pannello di amministrazione esiste solo quando il sito gira in locale
// (`npm run dev`). Nel build di produzione la voce di menu non viene generata
// e il ramo che la rende viene eliminato dal bundle. Non e' autenticazione —
// su un sito statico non puo' esserlo — ma toglie il pannello dal sito
// pubblicato, dove chiunque potrebbe altrimenti aprirlo.
const ADMIN_ENABLED = import.meta.env.DEV;

const VIEWS = ADMIN_ENABLED
  ? ['Home', 'Explore', 'Suggest', 'Upload', 'Credits', 'Admin', 'Data model']
  : ['Home', 'Explore', 'Suggest', 'Upload', 'Credits', 'Data model'];

const schemaFields = [
  'id',
  'title',
  'imageUrl',
  'thumbnailUrl',
  'latitude',
  'longitude',
  'placeName',
  'shotDate',
  'period',
  'technique',
  'element',
  'material',
  'tags',
  'notes',
  'license',
  'reviewStatus',
  'alotiaJsonUrl',
  'authorProfileId',
];

function makeClusterIcon(count: number, status: ReviewStatus) {
  return new DivIcon({
    className: '',
    html: `<span class="map-cluster ${status}">${count}</span>`,
    iconSize: [40, 40],
    iconAnchor: [20, 20],
  });
}

function makeMarkerIcon(status: ReviewStatus) {
  return new DivIcon({
    className: '',
    html: `<span class="map-pin ${status}"></span>`,
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  });
}

function MapZoomWatcher({ onZoom }: { onZoom: (zoom: number) => void }) {
  useMapEvents({
    zoomend(event) {
      onZoom(event.target.getZoom());
    },
  });

  return null;
}

/**
 * Leaflet misura il riquadro solo all'avvio: se poi cambia dimensione (layout che
 * si assesta, telefono ruotato) carica i quadranti per la misura vecchia e il resto
 * resta grigio. Qui la si rimisura a ogni cambio.
 */
function MapSizeWatcher() {
  const map = useMap();
  useEffect(() => {
    const container = map.getContainer();
    const observer = new ResizeObserver(() => map.invalidateSize());
    observer.observe(container);
    map.invalidateSize();
    return () => observer.disconnect();
  }, [map]);
  return null;
}

type MapGroup = {
  lat: number;
  lng: number;
  group: MasonryRecord[];
  label: string;
};

/**
 * Raggruppa le foto vicine in una griglia che si stringe con lo zoom (a zoom 3
 * celle di ~7,5°, a zoom 10 di ~0,06°): un gruppo si scioglie avvicinandosi, e
 * una foto isolata resta un puntino. Prima si raggruppava per paese, e le foto
 * senza paese finivano tutte in un unico gruppo piazzato nella media delle loro
 * posizioni, cioe' in mare.
 */
function groupByProximity(records: MasonryRecord[], zoom: number): MapGroup[] {
  if (zoom >= 13) {
    return records.map((record) => ({
      lat: record.lat as number,
      lng: record.lng as number,
      group: [record],
      label: record.location || record.country,
    }));
  }
  const cell = 60 / 2 ** zoom;
  const cells = new Map<string, MasonryRecord[]>();
  records.forEach((record) => {
    const key = `${Math.floor((record.lat as number) / cell)}:${Math.floor((record.lng as number) / cell)}`;
    cells.set(key, [...(cells.get(key) ?? []), record]);
  });
  return [...cells.values()].map((group) => {
    const places = [
      ...new Set(
        group.map((item) => item.country || item.location).filter(Boolean),
      ),
    ];
    return {
      lat:
        group.reduce((sum, item) => sum + (item.lat as number), 0) /
        group.length,
      lng:
        group.reduce((sum, item) => sum + (item.lng as number), 0) /
        group.length,
      group,
      label: places.slice(0, 3).join(', ') + (places.length > 3 ? '…' : ''),
    };
  });
}

function ArchiveMap({
  visibleRecords,
  onSelectRecords,
}: {
  visibleRecords: MasonryRecord[];
  onSelectRecords: (records: MasonryRecord[]) => void;
}) {
  const [zoom, setZoom] = useState(3);
  const groups = useMemo(
    () => groupByProximity(visibleRecords, zoom),
    [visibleRecords, zoom],
  );

  return (
    <MapContainer
      center={[45, 8]}
      zoom={3}
      minZoom={2}
      scrollWheelZoom
      className="archive-map"
    >
      {/* Quadranti OpenStreetMap all'indirizzo attuale: i sottodomini a/b/c.tile.…
          sono sconsigliati e servono peggio. (CARTO ora chiede una chiave d'accesso.) */}
      <TileLayer
        attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        url="https://tile.openstreetmap.org/{z}/{x}/{y}.png"
        maxZoom={19}
      />
      <MapZoomWatcher onZoom={setZoom} />
      <MapSizeWatcher />
      {groups.map(({ lat, lng, group, label }) =>
        group.length > 1 ? (
          <Marker
            key={group.map((item) => item.id).join('-')}
            position={[lat, lng]}
            icon={makeClusterIcon(group.length, group[0].status)}
          >
            <Popup>
              <button
                type="button"
                className="map-popup-link"
                onClick={() => onSelectRecords(group)}
              >
                <strong>{label || 'Archive photos'}</strong>
                <span>View {group.length} archive photos</span>
              </button>
            </Popup>
          </Marker>
        ) : (
          <Marker
            key={group[0].id}
            position={[lat, lng]}
            icon={makeMarkerIcon(group[0].status)}
          >
            <Popup>
              <button
                type="button"
                className="map-popup-link"
                onClick={() => onSelectRecords(group)}
              >
                <strong>{group[0].title}</strong>
                <span>
                  {[group[0].location, group[0].country]
                    .filter(Boolean)
                    .join(', ')}{' '}
                  · View photo
                </span>
              </button>
            </Popup>
          </Marker>
        ),
      )}
    </MapContainer>
  );
}

/**
 * Link diretto a una foto pubblicata: `#/record/<id>`. E' l'indirizzo che il bot
 * manda all'autore quando la foto va online. Solo le foto approvate: un link a
 * una foto non ancora pubblicata non apre nulla.
 */
function recordFromHash(): MasonryRecord | null {
  const match = window.location.hash.match(/^#\/record\/([\w-]+)$/);
  if (!match) return null;
  return (
    records.find(
      (record) => record.id === match[1] && record.status === 'approved',
    ) ?? null
  );
}

function App() {
  const [selectedRecord, setSelectedRecord] = useState<MasonryRecord | null>(
    recordFromHash,
  );
  const [activeView, setActiveView] = useState(() =>
    recordFromHash() ? 'Record' : 'Home',
  );
  const [selectedTag, setSelectedTag] = useState('all');
  const [selectedKind, setSelectedKind] = useState<'all' | 'mqi' | 'metric'>('all');

  // Avanti/indietro del browser e link incollati nella barra degli indirizzi.
  useEffect(() => {
    const follow = () => {
      const record = recordFromHash();
      if (record) {
        setSelectedRecord(record);
        setActiveView('Record');
      }
    };
    window.addEventListener('hashchange', follow);
    return () => window.removeEventListener('hashchange', follow);
  }, []);

  function openRecord(record: MasonryRecord) {
    setSelectedRecord(record);
    setActiveView('Record');
    if (record.status === 'approved')
      window.location.hash = `#/record/${record.id}`;
  }
  const [mapRecordIds, setMapRecordIds] = useState<string[] | null>(null);
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [liveSuggestions, setLiveSuggestions] =
    useState<Suggestion[]>(suggestions);

  const publicRecords = records.filter(
    (record) =>
      record.status === 'approved' &&
      record.lat !== null &&
      record.lng !== null,
  );
  const visibleRecords = publicRecords.filter(
    (record) =>
      (selectedTag === 'all' ||
        record.tags.some((tag) => tag.trim() === selectedTag)) &&
      (selectedKind === 'all' ||
        (selectedKind === 'mqi' ? Boolean(record.mqi) : hasMetric(record))),
  );
  const mqiCount = publicRecords.filter((record) => record.mqi).length;
  const metricCount = publicRecords.filter(hasMetric).length;
  const activeTags = [
    ...publicRecords.reduce((counts, record) => {
      record.tags.forEach((rawTag) => {
        const tag = rawTag.trim();
        if (tag) counts.set(tag, (counts.get(tag) ?? 0) + 1);
      });
      return counts;
    }, new Map<string, number>()),
  ]
    .map(([tag, count]) => ({ tag, count }))
    .sort((a, b) => b.count - a.count || a.tag.localeCompare(b.tag));
  const largestTagCount = activeTags[0]?.count ?? 1;
  const galleryRecords = mapRecordIds
    ? visibleRecords.filter((record) => mapRecordIds.includes(record.id))
    : visibleRecords;
  const approvedCount = records.filter(
    (record) => record.status === 'approved',
  ).length;
  const pendingCount = records.filter((r) => r.status === 'pending').length;

  function selectView(view: string) {
    setActiveView(view);
    setMobileMenuOpen(false);
  }

  function selectTag(tag: string) {
    setSelectedTag(tag);
    setMapRecordIds(null);
  }

  function showRecordsFromMap(mapRecords: MasonryRecord[]) {
    setMapRecordIds(mapRecords.map((record) => record.id));
    setActiveView('Explore');
    setMobileMenuOpen(false);
    window.setTimeout(
      () =>
        document
          .getElementById('photo-gallery')
          ?.scrollIntoView({ behavior: 'smooth', block: 'start' }),
      0,
    );
  }

  return (
    <main className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-30 border-b border-primary/30 bg-primary text-primary-foreground">
        <div className="mx-auto max-w-[1320px] px-4 sm:px-6">
          <div className="flex items-center justify-between gap-3 py-2.5">
            <div className="flex min-w-0 items-center gap-3">
              <div className="min-w-0">
                <p className="truncate text-[15px] font-semibold">
                  The Masonry Archive
                </p>
                <p className="hidden text-xs text-primary-foreground/75 sm:block">
                  Open, moderated, geolocated masonry image records
                </p>
              </div>
            </div>
            <nav className="hidden items-center gap-1 md:flex">
              {VIEWS.map((item) => (
                <Button
                  key={item}
                  variant="ghost"
                  onClick={() => selectView(item)}
                  className={
                    activeView === item
                      ? 'bg-white/15 text-white hover:bg-white/20 hover:text-white'
                      : 'text-white/85 hover:bg-white/10 hover:text-white'
                  }
                >
                  {item}
                </Button>
              ))}
            </nav>
            <div className="flex shrink-0 items-center gap-2">
              <Button
                onClick={() => selectView('Upload')}
                className="hidden bg-white text-primary hover:bg-white/90 sm:inline-flex"
              >
                <ImagePlus />
                Contribute
              </Button>
              <Button
                type="button"
                variant="ghost"
                size="icon"
                className="text-white hover:bg-white/15 hover:text-white md:hidden"
                aria-label={mobileMenuOpen ? 'Close menu' : 'Open menu'}
                aria-expanded={mobileMenuOpen}
                aria-controls="mobile-navigation"
                onClick={() => setMobileMenuOpen((open) => !open)}
              >
                {mobileMenuOpen ? <X /> : <Menu />}
              </Button>
            </div>
          </div>

          {mobileMenuOpen && (
            <nav
              id="mobile-navigation"
              className="grid grid-cols-2 gap-1 border-t border-white/20 py-2 md:hidden"
            >
              {VIEWS.map((item) => (
                <button
                  type="button"
                  key={item}
                  onClick={() => selectView(item)}
                  className={`rounded-md px-3 py-2.5 text-left text-sm font-semibold ${
                    activeView === item
                      ? 'bg-white/20 text-white'
                      : 'text-white/85 hover:bg-white/10'
                  }`}
                >
                  {item}
                </button>
              ))}
            </nav>
          )}
        </div>
      </header>

      <div
        className={`mx-auto grid max-w-[1320px] gap-4 px-4 pt-4 sm:px-6 ${
          (ADMIN_ENABLED && activeView === 'Admin') ||
          activeView === 'Credits' ||
          activeView === 'Record'
            ? ''
            : 'lg:grid-cols-[minmax(0,1fr)_360px]'
        }`}
      >
        <div
          className="min-w-0"
          hidden={
            (ADMIN_ENABLED && activeView === 'Admin') ||
            activeView === 'Credits' ||
            activeView === 'Record'
          }
        >
          <section className="min-h-[520px] overflow-hidden rounded-md border bg-card">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b px-4 py-3">
              <div>
                <h2 className="text-[1.45rem] font-semibold leading-tight">
                  World masonry image map
                </h2>
                <p className="text-sm text-muted-foreground">
                  Public records appear after review. Zoom in to split clustered
                  records into individual images.
                </p>
              </div>
              <div className="flex items-center gap-2">
                <Filter className="size-4 text-muted-foreground" />
                <select
                  value={selectedTag}
                  onChange={(event) => selectTag(event.target.value)}
                  className="h-9 rounded-md border bg-background px-3 text-sm"
                >
                  <option value="all">All tags</option>
                  {activeTags.map(({ tag, count }) => (
                    <option key={tag} value={tag}>
                      {tag} ({count})
                    </option>
                  ))}
                </select>
                {(mqiCount > 0 || metricCount > 0) && (
                  <select
                    value={selectedKind}
                    onChange={(event) => {
                      setSelectedKind(event.target.value as 'all' | 'mqi' | 'metric');
                      setMapRecordIds(null);
                    }}
                    className="h-9 rounded-md border bg-background px-3 text-sm"
                    aria-label="Photos with MQI panel or measurements"
                  >
                    <option value="all">All photos</option>
                    <option value="mqi">With MQI panel ({mqiCount})</option>
                    <option value="metric">With measurements ({metricCount})</option>
                  </select>
                )}
              </div>
            </div>
            <ArchiveMap
              visibleRecords={visibleRecords}
              onSelectRecords={showRecordsFromMap}
            />
          </section>
          <p className="px-1 py-3 text-sm text-muted-foreground">
            <a
              href="https://gcastellazzi.github.io"
              target="_blank"
              rel="noreferrer"
              className="font-semibold text-foreground underline-offset-4 hover:underline"
            >
              Giovanni Castellazzi
            </a>{' '}
            · Computational mechanics · Built heritage documentation
          </p>
        </div>

        <aside
          className={`grid gap-4 content-start ${
            activeView === 'Explore' ? 'explore-sidebar' : ''
          }`}
        >
          {activeView !== 'Credits' && activeView !== 'Record' && (
            <section className="rounded-md border bg-card p-4">
              <div className="grid grid-cols-3 gap-2">
                <Stat label="Approved" value={approvedCount.toString()} />
                <Stat label="Pending" value={pendingCount.toString()} />
                <Stat label="Tags" value={activeTags.length.toString()} />
              </div>
            </section>
          )}

          {activeView === 'Home' && (
            <section className="rounded-md border bg-card p-4">
              <h2 className="mb-3 text-lg font-semibold">About the archive</h2>
              <div className="grid gap-3">
                <Feature
                  icon={<ShieldCheck />}
                  title="Publication policy"
                  text="Source code can use MIT. Images and notes should use a content license such as CC BY 4.0 or CC0, accepted during upload."
                />
                <Feature
                  icon={<ImagePlus />}
                  title="Image limits"
                  text="Initial proposal: JPG, PNG, or WebP; max 12 MB original; generated public thumbnails around 1600 px and 480 px."
                />
                <Feature
                  icon={<ChevronRight />}
                  title="aLoTiA bridge"
                  text="When the image is tagged as an arch, the record can suggest aLoTiA and attach a JSON file for pressure-line study."
                />
              </div>
            </section>
          )}

          {activeView === 'Explore' && (
            <section className="explore-tag-panel rounded-md border bg-card p-4">
              <div className="mb-3 flex items-center justify-between gap-3">
                <div>
                  <h2 className="font-semibold">Explore by tag</h2>
                  <p className="text-xs text-muted-foreground">
                    Larger tags occur in more records.
                  </p>
                </div>
                <Globe2 className="size-4 text-muted-foreground" />
              </div>
              <div
                className="tag-cloud explore-tag-scroll"
                aria-label="Tags used in public records"
              >
                <button
                  type="button"
                  className={selectedTag === 'all' ? 'selected' : ''}
                  aria-pressed={selectedTag === 'all'}
                  onClick={() => selectTag('all')}
                >
                  All <span>{publicRecords.length}</span>
                </button>
                {activeTags.map(({ tag, count }) => {
                  const weight =
                    Math.log(count + 1) / Math.log(largestTagCount + 1);
                  return (
                    <button
                      type="button"
                      key={tag}
                      className={selectedTag === tag ? 'selected' : ''}
                      aria-pressed={selectedTag === tag}
                      aria-label={`${tag}: ${count} photos`}
                      onClick={() => selectTag(tag)}
                      style={{ fontSize: `${0.75 + weight * 0.55}rem` }}
                    >
                      {tag} <span>{count}</span>
                    </button>
                  );
                })}
              </div>
            </section>
          )}

          {activeView === 'Credits' && <CitationPanel />}

          {activeView === 'Record' && selectedRecord && (
            <RecordDetail
              key={selectedRecord.id}
              record={selectedRecord}
              siblings={
                selectedRecord.mqi
                  ? publicRecords.filter(
                      (item) => item.mqi?.panel === selectedRecord.mqi?.panel,
                    )
                  : []
              }
              onOpen={(item) => {
                openRecord(item);
                window.scrollTo({ top: 0, behavior: 'smooth' });
              }}
              onBack={() => {
                setActiveView('Explore');
                if (window.location.hash.startsWith('#/record/')) {
                  history.replaceState(
                    null,
                    '',
                    window.location.pathname + window.location.search,
                  );
                }
              }}
              onEdit={
                ADMIN_ENABLED
                  ? () => {
                      setActiveView('Admin');
                      window.scrollTo({ top: 0, behavior: 'smooth' });
                    }
                  : undefined
              }
            />
          )}

          {activeView === 'Suggest' && (
            <section className="rounded-md border bg-card p-4">
              <h2 className="mb-3 font-semibold">
                Suggest a tag or correction
              </h2>
              <SuggestForm
                records={publicRecords}
                onSubmit={(suggestion) =>
                  setLiveSuggestions((current) => [suggestion, ...current])
                }
              />
            </section>
          )}

          {activeView === 'Upload' && (
            <section className="rounded-md border bg-card p-4">
              <h2 className="mb-1 font-semibold">
                Contribute through Telegram
              </h2>
              <p className="mb-4 text-sm text-muted-foreground">
                The quickest way to send photos is our Telegram bot. Every photo
                is reviewed by hand before it becomes public.
              </p>
              <div className="flex flex-col items-start gap-4">
                <a
                  className="block w-44 shrink-0 rounded-md border bg-white p-2"
                  href="https://t.me/the_masonry_archive_bot"
                  rel="noreferrer"
                  target="_blank"
                >
                  <img
                    alt="QR code that opens the Telegram bot @the_masonry_archive_bot"
                    className="block w-full"
                    height={160}
                    src={`${import.meta.env.BASE_URL}telegram-bot-qr.svg`}
                    width={160}
                  />
                </a>
                <div className="min-w-0 w-full text-sm">
                  <p className="mb-2">
                    Scan the code or open{' '}
                    <a
                      className="font-medium break-all underline underline-offset-2"
                      href="https://t.me/the_masonry_archive_bot"
                      rel="noreferrer"
                      target="_blank"
                    >
                      @the_masonry_archive_bot
                    </a>
                    , then tap <strong>Start</strong>.
                  </p>
                  <ol className="list-decimal space-y-1 pl-5 text-muted-foreground">
                    <li>
                      <span className="text-foreground">
                        Have an invitation code?
                      </span>{' '}
                      Type it in the chat.
                    </li>
                    <li>
                      <span className="text-foreground">No code?</span> Write in
                      one message who you are (name, institution, role) and why
                      you would like to contribute. The administrator will reply
                      in the chat.
                    </li>
                    <li>
                      Choose Italian or English, register, and send your photos{' '}
                      <span className="text-foreground">as files</span>, so they
                      keep their GPS position. Add a comment saying why each
                      photo matters, for example “evident decay of the mortar
                      joints”.
                    </li>
                  </ol>
                </div>
              </div>
            </section>
          )}

          {ADMIN_ENABLED && activeView === 'Admin' && (
            <div className="space-y-3">
              <div className="rounded-md border bg-card p-4">
                <h2 className="mb-1 font-semibold">Admin review queue</h2>
                <p className="text-sm text-muted-foreground">
                  Photo strip, preview and cataloguing. Changes remain as a
                  browser draft: the JSON export downloads
                  <code className="mx-1">records.json</code> and
                  <code className="mx-1">suggestions.json</code> to be saved in
                  <code className="mx-1">src/data/</code>.
                </p>
              </div>
              <AdminPanel
                initialRecords={records}
                initialSuggestions={liveSuggestions}
                initialExcluded={excluded}
                tagVocabulary={TAGS}
                initialSelectedId={selectedRecord?.id}
              />
            </div>
          )}

          {activeView === 'Data model' && (
            <section className="rounded-md border bg-card p-4">
              <h2 className="mb-1 font-semibold">Data model</h2>
              <p className="mb-4 text-sm text-muted-foreground">
                Recommended static frontend plus external services for auth,
                email, storage, and moderation.
              </p>
              <div className="space-y-3">
                <AdminRow icon={<Database />} text="GitHub Pages frontend" />
                <AdminRow
                  icon={<FileJson />}
                  text="Optional aLoTiA JSON link"
                />
                <AdminRow icon={<MapPin />} text="OpenStreetMap coordinates" />
                <AdminRow icon={<UserRound />} text="Minimal public profiles" />
              </div>
              <div className="mt-4 flex flex-wrap gap-1">
                {schemaFields.map((field) => (
                  <span className="tag" key={field}>
                    {field}
                  </span>
                ))}
              </div>
            </section>
          )}
        </aside>
      </div>

      {activeView === 'Explore' && (
        <section
          id="photo-gallery"
          className="mx-auto max-w-[1320px] scroll-mt-20 px-4 pb-8 pt-2 sm:px-6"
        >
          <div className="flex items-baseline justify-between gap-3 border-b pb-3">
            <div>
              <h2 className="text-xl font-semibold">
                {mapRecordIds
                  ? 'Photos selected on the map'
                  : [
                      selectedTag === 'all' ? 'All photos' : `Tagged “${selectedTag}”`,
                      selectedKind === 'mqi'
                        ? 'with MQI panel'
                        : selectedKind === 'metric'
                          ? 'with measurements'
                          : '',
                    ]
                      .filter(Boolean)
                      .join(' · ')}
              </h2>
              {mapRecordIds && (
                <button
                  type="button"
                  className="mt-1 text-sm font-semibold text-primary hover:underline"
                  onClick={() => setMapRecordIds(null)}
                >
                  Show all filtered photos
                </button>
              )}
            </div>
            <span className="shrink-0 text-sm text-muted-foreground">
              {galleryRecords.length}{' '}
              {galleryRecords.length === 1 ? 'photo' : 'photos'}
            </span>
          </div>
          <div className="thumbnail-grid mt-4">
            {galleryRecords.map((record) => (
              <button
                type="button"
                key={record.id}
                className="thumbnail-card"
                title={`${record.title} — ${record.location}, ${record.country}`}
                onClick={() => {
                  openRecord(record);
                  window.scrollTo({ top: 0, behavior: 'smooth' });
                }}
              >
                {/* eslint-disable-next-line next/no-img-element */}
                <img
                  src={`${BASE}${record.thumbnail}`}
                  alt={record.title}
                  loading="lazy"
                />
                <span>{record.title}</span>
                <RecordBadges record={record} />
              </button>
            ))}
          </div>
        </section>
      )}
    </main>
  );
}

function RecordDetail({
  record,
  siblings,
  onOpen,
  onBack,
  onEdit,
}: {
  record: MasonryRecord;
  siblings: MasonryRecord[];
  onOpen: (record: MasonryRecord) => void;
  onBack: () => void;
  onEdit?: () => void;
}) {
  // I segni si vedono solo a richiesta: la foto resta pulita per chi la guarda.
  // (Il componente ha key={record.id}: cambiando foto si riparte nascosti.)
  const [showMeasures, setShowMeasures] = useState(false);
  const details = [
    [
      'Location',
      [record.location, record.state, record.country]
        .filter(Boolean)
        .join(', '),
    ],
    [
      'Coordinates',
      record.lat !== null && record.lng !== null
        ? `${record.lat.toFixed(6)}, ${record.lng.toFixed(6)}`
        : '',
    ],
    ['Period', record.period],
    ['Element', record.element],
    ['Technique', record.technique],
    ['Material', record.material],
    ['Captured', record.capturedAt ? record.capturedAt.slice(0, 10) : ''],
    ['Camera', record.camera ?? ''],
    [
      'Image dimensions',
      record.width && record.height
        ? `${record.width} × ${record.height} px`
        : '',
    ],
    ['Altitude', record.altitude != null ? `${record.altitude} m` : ''],
    ['Bearing', record.bearing != null ? `${record.bearing.toFixed(0)}°` : ''],
    ['Author', [record.author, record.affiliation].filter(Boolean).join(' · ')],
    ['Licence', record.license ?? ''],
  ].filter((detail): detail is [string, string] => Boolean(detail[1]));

  return (
    <article className="rounded-md border bg-card p-4 sm:p-6">
      <button
        type="button"
        onClick={onBack}
        className="mb-5 inline-flex items-center gap-2 text-sm font-semibold text-primary hover:underline"
      >
        <ArrowLeft className="size-4" />
        Back to Explore
      </button>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1.45fr)_minmax(300px,0.75fr)]">
        <figure className="min-w-0">
          <div className="flex min-h-[420px] items-center justify-center overflow-hidden rounded-md bg-muted">
            {/* La derivata da 480 px e' versionata e quindi sempre disponibile
                anche sul sito statico pubblicato. */}
            <div className="relative">
              {/* eslint-disable-next-line next/no-img-element */}
              <img
                src={`${BASE}${record.thumbnail}`}
                alt={record.title}
                className="block max-h-[76vh] max-w-full object-contain"
              />
              {showMeasures && record.metric && (
                <MetricOverlay metric={record.metric} />
              )}
            </div>
          </div>
          {hasMetric(record) && (
            <button
              type="button"
              onClick={() => setShowMeasures((on) => !on)}
              aria-pressed={showMeasures}
              className="mt-2 inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-sm font-semibold text-primary hover:bg-muted"
            >
              📏 {showMeasures ? 'Hide measurements' : 'Show measurements'}
            </button>
          )}
          <figcaption className="mt-3 flex flex-wrap items-center justify-between gap-3 text-sm text-muted-foreground">
            <span>
              {record.location}, {record.country}
            </span>
            <a
              href={`${BASE}${record.thumbnail}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center gap-1.5 font-semibold text-primary underline-offset-4 hover:underline"
            >
              View full image
              <ExternalLink className="size-3.5" />
            </a>
          </figcaption>
          <ImageDownload record={record} />
        </figure>

        <div className="min-w-0">
          <div className="flex items-center justify-between gap-3">
            <p className="text-xs font-semibold uppercase tracking-wide text-primary">
              Archive record
            </p>
            {onEdit && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={onEdit}
              >
                <Pencil />
                Edit in Admin
              </Button>
            )}
          </div>
          <h1 className="mt-1 text-3xl font-semibold leading-tight">
            {record.title}
          </h1>
          {record.notes && (
            <p className="mt-4 leading-7 text-muted-foreground">
              {record.notes}
            </p>
          )}

          <dl className="mt-6 divide-y rounded-md border">
            {details.map(([label, value]) => (
              <div
                key={label}
                className="grid gap-1 px-3 py-2.5 sm:grid-cols-[120px_minmax(0,1fr)]"
              >
                <dt className="text-xs font-semibold uppercase text-muted-foreground">
                  {label}
                </dt>
                <dd className="text-sm">{value}</dd>
              </div>
            ))}
          </dl>

          <MqiSection record={record} siblings={siblings} onOpen={onOpen} />

          <div className="mt-5 flex flex-wrap gap-2">
            {record.tags.map((tag) => (
              <span className="tag" key={tag}>
                {tag}
              </span>
            ))}
          </div>

          {record.hasAlotiaJson && record.alotiaJsonUrl && (
            <a
              href={record.alotiaJsonUrl}
              target="_blank"
              rel="noreferrer"
              className="mt-5 inline-flex items-center gap-1.5 text-sm font-semibold text-primary hover:underline"
            >
              Open aLoTiA record
              <ExternalLink className="size-3.5" />
            </a>
          )}
        </div>
      </div>
    </article>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="rounded-md border bg-muted p-3">
      <p className="text-2xl font-semibold text-primary">{value}</p>
      <p className="text-xs text-muted-foreground">{label}</p>
    </div>
  );
}

function AdminRow({ icon, text }: { icon: React.ReactNode; text: string }) {
  return (
    <div className="flex items-center gap-3 rounded-md border bg-background p-3 text-sm">
      <span className="text-primary [&_svg]:size-4">{icon}</span>
      <span>{text}</span>
    </div>
  );
}

function Feature({
  icon,
  title,
  text,
}: {
  icon: React.ReactNode;
  title: string;
  text: string;
}) {
  return (
    <article className="flex items-start gap-3 rounded-md border bg-card p-3">
      <div className="flex size-8 shrink-0 items-center justify-center rounded-md bg-accent text-accent-foreground [&_svg]:size-4">
        {icon}
      </div>
      <div className="min-w-0">
        <h2 className="font-semibold leading-5">{title}</h2>
        <p className="mt-0.5 text-sm leading-5 text-muted-foreground">{text}</p>
      </div>
    </article>
  );
}

export default App;
