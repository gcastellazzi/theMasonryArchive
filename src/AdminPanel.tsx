import {
  AlertCircle,
  Camera,
  Check,
  Compass,
  Download,
  MapPin,
  Plus,
  Save,
  Trash2,
  Undo2,
  X,
} from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Button } from '@/components/ui/button';
import {
  hasValidPosition,
  missingFields,
  type MasonryRecord,
  type Suggestion,
} from './types';
import { knownTags, suggestionsFor } from './vocabulary';

const BASE = import.meta.env.BASE_URL;

/** Bozze di catalogazione, per non perdere il lavoro chiudendo la scheda. */
const DRAFT_KEY = 'masonry-archive:admin-draft';

type Filter = 'todo' | 'suggested' | 'pending' | 'approved' | 'all';

const FILTERS: { id: Filter; label: string }[] = [
  { id: 'todo', label: 'To catalogue' },
  { id: 'suggested', label: 'With suggestions' },
  { id: 'pending', label: 'Pending' },
  { id: 'approved', label: 'Approved' },
  { id: 'all', label: 'All' },
];

/** Dove si era arrivati: filtro, foto corrente e le successive, per riprendere da li'. */
const RESUME_KEY = 'masonry-archive:admin-resume';
/** Ultime coordinate inserite a mano, per le serie di scatti senza GPS. */
const LAST_POSITION_KEY = 'masonry-archive:admin-last-position';

type Resume = { filter: Filter; ids: string[] };
type LastPosition = { lat: number; lng: number; recordId: string };

function readJson<T>(key: string): T | null {
  try {
    return JSON.parse(localStorage.getItem(key) ?? 'null') as T | null;
  } catch {
    return null;
  }
}

function writeJson(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage non disponibile: si perde solo la comodita'.
  }
}

function matchesFilter(
  record: MasonryRecord,
  filter: Filter,
  suggestedIds: Set<string>,
) {
  switch (filter) {
    case 'todo':
      return missingFields(record).length > 0;
    case 'suggested':
      return suggestedIds.has(record.id);
    case 'all':
      return true;
    default:
      return record.status === filter;
  }
}

/**
 * Punto di ripresa: la foto su cui ci si era fermati o, se nel frattempo e'
 * uscita dal filtro (approvata, eliminata), la prima delle successive ancora dentro.
 */
function resumePoint(records: MasonryRecord[], suggestions: Suggestion[]) {
  const saved = readJson<Resume>(RESUME_KEY);
  if (!saved?.ids?.length) return null;
  const byId = new Map(records.map((record) => [record.id, record]));
  const suggestedIds = new Set(
    suggestions
      .filter(
        (s) =>
          s.status === 'pending' && byId.get(s.recordId)?.status === 'pending',
      )
      .map((s) => s.recordId),
  );
  const id = saved.ids.find((candidate) => {
    const record = byId.get(candidate);
    return record && matchesFilter(record, saved.filter, suggestedIds);
  });
  return id ? { filter: saved.filter, id } : null;
}

function loadDraft(): Record<string, Partial<MasonryRecord>> {
  try {
    return JSON.parse(localStorage.getItem(DRAFT_KEY) ?? '{}');
  } catch {
    return {};
  }
}

function download(filename: string, payload: unknown) {
  const blob = new Blob([JSON.stringify(payload, null, 2) + '\n'], {
    type: 'application/json',
  });
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export function AdminPanel({
  initialRecords,
  initialSuggestions,
  initialExcluded,
  tagVocabulary,
  initialSelectedId,
}: {
  initialRecords: MasonryRecord[];
  initialSuggestions: Suggestion[];
  initialExcluded: string[];
  tagVocabulary: string[];
  initialSelectedId?: string;
}) {
  const [records, setRecords] = useState(() => {
    const draft = loadDraft();
    return Object.keys(draft).length
      ? initialRecords.map((record) =>
          draft[record.id] ? { ...record, ...draft[record.id] } : record,
        )
      : initialRecords;
  });
  const [suggestions, setSuggestions] = useState(initialSuggestions);
  // Un link a una foto precisa vince; altrimenti si riprende da dove si era rimasti.
  const [resume] = useState(() =>
    initialSelectedId ? null : resumePoint(initialRecords, initialSuggestions),
  );
  const [filter, setFilter] = useState<Filter>(
    initialSelectedId ? 'all' : (resume?.filter ?? 'todo'),
  );
  // Senza link e senza punto di ripresa si apre la prima foto da catalogare,
  // non la prima dell'archivio: con il filtro vuoto si vede il messaggio
  // "nessuna foto", invece di una foto approvata che sembra in attesa.
  const [selectedId, setSelectedId] = useState(
    () =>
      initialSelectedId ??
      resume?.id ??
      initialRecords.find((record) => missingFields(record).length > 0)?.id ??
      '',
  );
  const [lastPosition, setLastPosition] = useState(() =>
    readJson<LastPosition>(LAST_POSITION_KEY),
  );
  // Cambia quando le coordinate vengono scritte dal pulsante: i campi sono non
  // controllati, e senza una chiave nuova continuerebbero a mostrare il vuoto.
  const [positionVersion, setPositionVersion] = useState(0);
  // Selezione multipla nel rullino, per eliminare piu' foto in un colpo.
  const [marked, setMarked] = useState<Set<string>>(() => new Set());
  const lastMarked = useRef<string | null>(null);
  const [dirty, setDirty] = useState(() => Object.keys(loadDraft()).length > 0);
  const [tagDraft, setTagDraft] = useState('');
  const [excluded, setExcluded] = useState<string[]>(initialExcluded);
  // Quando la pagina ha preso i dati: il server rifiuta il salvataggio se i file
  // sono cambiati dopo (vedi tools/vite-admin-save.ts).
  const loadedAt = useRef(Date.now());
  const [saving, setSaving] = useState<
    'idle' | 'busy' | 'done' | 'error' | 'stale'
  >('idle');
  const stripRef = useRef<HTMLFieldSetElement>(null);

  // Dopo un'approvazione la selezione salta alla foto seguente: il rullino la
  // porta in vista da solo, altrimenti su centinaia di miniature si perde.
  useEffect(() => {
    const strip = stripRef.current;
    const active = strip?.querySelector('[data-selected]');
    active?.scrollIntoView({
      behavior: 'smooth',
      block: 'nearest',
      inline: 'center',
    });
  }, [selectedId]);

  const vocabularies = useMemo(
    () => ({
      element: suggestionsFor('element', records),
      technique: suggestionsFor('technique', records),
      material: suggestionsFor('material', records),
      period: suggestionsFor('period', records),
    }),
    [records],
  );
  const allTags = useMemo(() => knownTags(records), [records]);

  // Foto con proposte ancora da esaminare (utenti o modello notturno).
  // Proposte ancora da esaminare: aperte e su foto che esistono e non sono approvate.
  // Quelle di foto approvate o eliminate non contano piu' (restano nel file).
  const reviewable = useMemo(() => {
    const live = new Map(records.map((record) => [record.id, record.status]));
    return suggestions.filter(
      (s) =>
        s.status === 'pending' &&
        live.has(s.recordId) &&
        live.get(s.recordId) !== 'approved',
    );
  }, [suggestions, records]);
  const suggestedIds = useMemo(
    () => new Set(reviewable.map((s) => s.recordId)),
    [reviewable],
  );

  const visible = useMemo(() => {
    switch (filter) {
      case 'todo':
        return records.filter((record) => missingFields(record).length > 0);
      case 'suggested':
        return records.filter((record) => suggestedIds.has(record.id));
      case 'pending':
        return records.filter((record) => record.status === 'pending');
      case 'approved':
        return records.filter((record) => record.status === 'approved');
      default:
        return records;
    }
  }, [records, filter, suggestedIds]);

  const selected =
    records.find((record) => record.id === selectedId) ?? visible[0];

  // Si salva la foto corrente e le successive dell'elenco: alla riapertura si
  // riparte dalla prima che sia ancora nel filtro.
  useEffect(() => {
    if (!selected) return;
    const at = visible.findIndex((record) => record.id === selected.id);
    const ids = [
      selected.id,
      ...visible.slice(at + 1, at + 30).map((record) => record.id),
    ];
    writeJson(RESUME_KEY, { filter, ids } satisfies Resume);
  }, [selected, visible, filter]);

  const openSuggestions = reviewable.filter(
    (item) => item.recordId === selected?.id,
  );
  const pendingSuggestionCount = reviewable.length;

  // Cambiando filtro si apre la prima foto dell'elenco: altrimenti resterebbe
  // selezionata una foto che il nuovo filtro non mostra.
  function chooseFilter(next: Filter) {
    setFilter(next);
    const first = records.find((record) =>
      next === 'todo'
        ? missingFields(record).length > 0
        : next === 'suggested'
          ? suggestedIds.has(record.id)
          : next === 'all' || record.status === next,
    );
    setSelectedId(first?.id ?? '');
  }

  function update(id: string, patch: Partial<MasonryRecord>) {
    if ('lat' in patch || 'lng' in patch) {
      const current = records.find((record) => record.id === id);
      const merged = current ? { ...current, ...patch } : null;
      if (merged && hasValidPosition(merged)) {
        const position = { lat: merged.lat!, lng: merged.lng!, recordId: id };
        setLastPosition(position);
        writeJson(LAST_POSITION_KEY, position);
      }
    }
    setRecords((current) =>
      current.map((record) =>
        record.id === id ? { ...record, ...patch } : record,
      ),
    );
    setDirty(true);
    try {
      const draft = loadDraft();
      draft[id] = { ...draft[id], ...patch };
      localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    } catch {
      // Spazio esaurito o storage disabilitato: la sessione corrente regge lo stesso.
    }
  }

  function toggleTag(record: MasonryRecord, tag: string) {
    const tags = record.tags.includes(tag)
      ? record.tags.filter((item) => item !== tag)
      : [...record.tags, tag];
    update(record.id, { tags });
  }

  function reviewSuggestion(suggestion: Suggestion, accept: boolean) {
    if (accept) {
      const record = records.find((item) => item.id === suggestion.recordId);
      if (record) {
        if (suggestion.kind === 'tag') {
          if (!record.tags.includes(suggestion.value)) {
            update(record.id, { tags: [...record.tags, suggestion.value] });
          }
        } else if (suggestion.field) {
          update(record.id, {
            [suggestion.field]: suggestion.value,
          } as Partial<MasonryRecord>);
        }
      }
    }
    setSuggestions((current) =>
      current.map((item) =>
        item.id === suggestion.id
          ? {
              ...item,
              status: accept ? 'approved' : 'rejected',
              reviewedAt: new Date().toISOString(),
            }
          : item,
      ),
    );
    setDirty(true);
  }

  /**
   * Le proposte aperte di una foto applicate al record, in un'unica modifica:
   * applicarle una alla volta farebbe partire ogni tag dalla stessa lista di
   * partenza, e resterebbe solo l'ultimo.
   */
  function mergeSuggestions(record: MasonryRecord) {
    const open = suggestions.filter(
      (item) => item.recordId === record.id && item.status === 'pending',
    );
    const patch: Partial<MasonryRecord> = {};
    const tags = [...record.tags];
    for (const suggestion of open) {
      if (suggestion.kind === 'tag') {
        if (!tags.includes(suggestion.value)) tags.push(suggestion.value);
      } else if (suggestion.field) {
        Object.assign(patch, { [suggestion.field]: suggestion.value });
      }
    }
    if (tags.length !== record.tags.length) patch.tags = tags;
    return { open, patch, merged: { ...record, ...patch } };
  }

  function acceptAllSuggestions(record: MasonryRecord, alsoApprove = false) {
    const { open, patch, merged } = mergeSuggestions(record);
    if (!open.length) return;
    // Stessa regola del pulsante Approve: si approva solo una scheda completa.
    const approve = alsoApprove && missingFields(merged).length === 0;
    update(record.id, approve ? { ...patch, status: 'approved' } : patch);
    const ids = new Set(open.map((item) => item.id));
    const reviewedAt = new Date().toISOString();
    setSuggestions((current) =>
      current.map((item) =>
        ids.has(item.id) ? { ...item, status: 'approved', reviewedAt } : item,
      ),
    );
    setDirty(true);
    if (approve) advance();
  }

  async function saveToDisk() {
    setSaving('busy');
    try {
      const response = await fetch(`${BASE}__admin/save`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          'records.json': records,
          'suggestions.json': suggestions,
          'excluded.json': excluded,
          __loadedAt: loadedAt.current,
        }),
      });
      if (response.status === 409) {
        setSaving('stale');
        return;
      }
      if (!response.ok) throw new Error(await response.text());
      loadedAt.current = Date.now();
      localStorage.removeItem(DRAFT_KEY);
      setDirty(false);
      setSaving('done');
      setTimeout(() => setSaving('idle'), 2500);
    } catch (error) {
      console.error('save failed', error);
      setSaving('error');
    }
  }

  function addTag() {
    const tag = tagDraft.trim();
    if (!tag || !selected) return;
    if (!selected.tags.includes(tag)) {
      update(selected.id, { tags: [...selected.tags, tag] });
    }
    setTagDraft('');
  }

  function remove(record: MasonryRecord) {
    const label = record.title || record.sourceFile || record.id;
    if (!window.confirm(`Remove “${label}” from the archive?`)) return;

    advance();
    setRecords((current) => current.filter((item) => item.id !== record.id));
    if (record.sourceHash) {
      setExcluded((current) =>
        current.includes(record.sourceHash!)
          ? current
          : [...current, record.sourceHash!],
      );
    }
    setSuggestions((current) =>
      current.filter((item) => item.recordId !== record.id),
    );
    setDirty(true);
    try {
      const draft = loadDraft();
      delete draft[record.id];
      localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    } catch {
      // Storage non disponibile: la sessione corrente resta comunque coerente.
    }
  }

  function toggleMark(id: string, range: boolean) {
    setMarked((current) => {
      const next = new Set(current);
      const anchor = lastMarked.current;
      if (range && anchor) {
        const ids = visible.map((record) => record.id);
        const [from, to] = [ids.indexOf(anchor), ids.indexOf(id)].sort(
          (a, b) => a - b,
        );
        if (from >= 0)
          ids.slice(from, to + 1).forEach((item) => next.add(item));
      } else if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
    lastMarked.current = id;
  }

  /** Come remove(), per tutte le foto selezionate: una sola conferma. */
  function removeMarked() {
    const doomed = records.filter((record) => marked.has(record.id));
    if (!doomed.length) return;
    if (!window.confirm(`Remove ${doomed.length} photos from the archive?`))
      return;
    const ids = new Set(doomed.map((record) => record.id));
    if (selected && ids.has(selected.id)) {
      const next = visible.find((record) => !ids.has(record.id));
      if (next) setSelectedId(next.id);
    }
    setRecords((current) => current.filter((item) => !ids.has(item.id)));
    const hashes = doomed
      .map((record) => record.sourceHash)
      .filter(Boolean) as string[];
    setExcluded((current) => [
      ...current,
      ...hashes.filter((hash) => !current.includes(hash)),
    ]);
    setSuggestions((current) =>
      current.filter((item) => !ids.has(item.recordId)),
    );
    setMarked(new Set());
    setDirty(true);
    try {
      const draft = loadDraft();
      ids.forEach((id) => delete draft[id]);
      localStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    } catch {
      // Storage non disponibile: la sessione corrente resta comunque coerente.
    }
  }

  /** Passa alla foto successiva ancora da catalogare. */
  function advance() {
    const queue = visible.filter((record) => record.id !== selected?.id);
    // Finita la coda si resta sul messaggio di filtro vuoto, non sull'ultima foto.
    setSelectedId(queue[0]?.id ?? '');
  }

  function approve(record: MasonryRecord) {
    update(record.id, { status: 'approved' });
    advance();
  }

  const header = (
    <header className="flex flex-wrap items-center justify-between gap-3 rounded-md border bg-card p-3">
      <div className="flex flex-wrap gap-1">
        {FILTERS.map((item) => (
          <button
            key={item.id}
            type="button"
            onClick={() => chooseFilter(item.id)}
            className={`rounded-md px-3 py-1.5 text-sm ${
              filter === item.id
                ? 'bg-primary text-primary-foreground'
                : 'border bg-background hover:bg-muted'
            }`}
          >
            {item.label}
            <span className="ml-1.5 opacity-70">
              {item.id === 'todo'
                ? records.filter((r) => missingFields(r).length).length
                : item.id === 'suggested'
                  ? records.filter((r) => suggestedIds.has(r.id)).length
                  : item.id === 'all'
                    ? records.length
                    : records.filter((r) => r.status === item.id).length}
            </span>
          </button>
        ))}
      </div>
      <div className="flex items-center gap-2">
        {pendingSuggestionCount > 0 && (
          <button
            type="button"
            onClick={() => chooseFilter('suggested')}
            className="rounded-md bg-accent px-2 py-1 text-xs text-accent-foreground hover:underline"
          >
            {pendingSuggestionCount} suggestions to review
          </button>
        )}
        <Button
          size="sm"
          variant={dirty ? 'default' : 'outline'}
          onClick={saveToDisk}
          disabled={saving === 'busy'}
        >
          {saving === 'done' ? <Check /> : <Save />}
          {saving === 'busy'
            ? 'Saving…'
            : saving === 'done'
              ? 'Saved to src/data'
              : dirty
                ? 'Save changes'
                : 'Save'}
        </Button>
        <Button
          size="sm"
          variant="ghost"
          title="Download the three JSON files to move them manually"
          onClick={() => {
            download('records.json', records);
            download('suggestions.json', suggestions);
            download('excluded.json', excluded);
          }}
        >
          <Download />
        </Button>
      </div>
      {saving === 'stale' && (
        <p className="w-full text-xs text-destructive">
          Not saved: the data files changed after this page was opened (another
          tab, the nightly proposals or the bot). Saving would overwrite those
          changes. Reload the page: edits to records are kept as a draft, but
          decisions on suggestions made in this tab must be redone.
        </p>
      )}
      {saving === 'error' && (
        <p className="w-full text-xs text-destructive">
          Save failed. Is the development server running? Alternatively,
          download the JSON files using the adjacent button and copy them to
          <code className="mx-1">src/data/</code>.
        </p>
      )}
    </header>
  );

  // Filtro vuoto (es. dopo aver approvato o eliminato l'ultima foto): la barra con
  // filtri e Save resta visibile, altrimenti le modifiche non si potrebbero salvare.
  if (!selected) {
    return (
      <section className="space-y-4">
        {header}
        <div className="rounded-md border bg-card p-6 text-sm text-muted-foreground">
          No photos left in this filter. Save your changes, or choose another
          filter above.
        </div>
      </section>
    );
  }

  const missing = missingFields(selected);
  // Cosa mancherebbe ancora dopo aver accettato tutte le proposte aperte.
  const missingAfterSuggestions = missingFields(
    mergeSuggestions(selected).merged,
  );

  return (
    <section className="space-y-4">
      {header}

      {marked.size > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-destructive/40 bg-destructive/5 p-2 text-sm">
          <strong className="font-medium">{marked.size} selected</strong>
          <Button
            size="sm"
            variant="outline"
            onClick={() =>
              setMarked(new Set(visible.map((record) => record.id)))
            }
          >
            Select all in filter ({visible.length})
          </Button>
          <Button
            size="sm"
            variant="outline"
            onClick={() => setMarked(new Set())}
          >
            <X />
            Clear
          </Button>
          <Button
            size="sm"
            variant="outline"
            className="text-destructive"
            onClick={removeMarked}
          >
            <Trash2 />
            Delete selected
          </Button>
        </div>
      )}

      {/* Rullino: miniature da 160 px, caricate pigramente. Va a capo e
          scorre in verticale: in fila unica 750 foto rendevano la pagina
          larga decine di metri. */}
      <fieldset
        ref={stripRef}
        className="grid max-h-[300px] grid-cols-[repeat(auto-fill,minmax(104px,1fr))] gap-2 overflow-y-auto rounded-md border bg-card p-2"
      >
        <legend className="sr-only">Photo strip</legend>
        {visible.map((record) => {
          const isSelected = record.id === selected.id;
          const isMarked = marked.has(record.id);
          return (
            <div key={record.id} className="relative">
              <button
                type="button"
                aria-pressed={isSelected}
                data-selected={isSelected || undefined}
                onClick={(event) => {
                  // Ctrl/⌘ aggiunge o toglie dalla selezione, Maiusc seleziona un intervallo.
                  if (event.metaKey || event.ctrlKey || event.shiftKey) {
                    toggleMark(record.id, event.shiftKey);
                  } else {
                    setSelectedId(record.id);
                  }
                }}
                title={`${record.sourceFile ?? record.id} · ${record.location || 'no location'}`}
                className={`relative block w-full overflow-hidden rounded-md border-2 transition ${
                  isMarked
                    ? 'border-destructive'
                    : isSelected
                      ? 'border-primary'
                      : 'border-transparent hover:border-muted-foreground/40'
                }`}
              >
                {/* eslint-disable-next-line next/no-img-element */}
                <img
                  src={`${BASE}${record.strip}`}
                  alt=""
                  loading="lazy"
                  decoding="async"
                  width={104}
                  height={78}
                  className="h-[78px] w-full bg-muted object-cover"
                />
                <span
                  className={`status-dot absolute right-1 top-1 ${
                    record.status === 'approved' ? '' : 'pending'
                  }`}
                />
                {missingFields(record).length > 0 && (
                  <span className="absolute bottom-0 left-0 right-0 bg-background/85 py-0.5 text-[10px] font-medium">
                    {missingFields(record).length} fields
                  </span>
                )}
              </button>
              <input
                type="checkbox"
                aria-label={`Select ${record.sourceFile ?? record.id}`}
                checked={isMarked}
                onChange={(event) =>
                  toggleMark(
                    record.id,
                    (event.nativeEvent as MouseEvent).shiftKey,
                  )
                }
                className="absolute left-1 top-1 size-4 cursor-pointer accent-[var(--destructive)]"
              />
            </div>
          );
        })}
      </fieldset>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div className="space-y-3">
          <figure className="overflow-hidden rounded-md border bg-card">
            {/* eslint-disable-next-line next/no-img-element */}
            <img
              key={selected.id}
              src={`${BASE}${selected.thumbnail}`}
              alt={selected.title || selected.sourceFile || selected.id}
              className="max-h-[520px] w-full bg-muted object-contain"
            />
            <figcaption className="flex flex-wrap gap-x-4 gap-y-1 border-t px-3 py-2 text-xs text-muted-foreground">
              <span className="inline-flex items-center gap-1">
                <MapPin className="size-3" />
                {selected.location
                  ? `${selected.location}${selected.country ? `, ${selected.country}` : ''}`
                  : 'no location'}
              </span>
              {selected.lat !== null && selected.lng !== null && (
                <span>
                  {selected.lat.toFixed(5)}, {selected.lng.toFixed(5)}
                  {selected.altitude != null && ` · ${selected.altitude} m`}
                </span>
              )}
              {selected.bearing != null && (
                <span className="inline-flex items-center gap-1">
                  <Compass className="size-3" />
                  {selected.bearing.toFixed(0)}°
                </span>
              )}
              {selected.capturedAt && (
                <span>{selected.capturedAt.slice(0, 10)}</span>
              )}
              {selected.camera && (
                <span className="inline-flex items-center gap-1">
                  <Camera className="size-3" />
                  {selected.camera}
                </span>
              )}
              <span className="ml-auto font-mono">{selected.sourceFile}</span>
            </figcaption>
          </figure>

          {openSuggestions.length > 0 && (
            <div className="rounded-md border bg-card p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
                <h3 className="text-sm font-semibold">
                  Suggestions for this photo
                </h3>
                <div className="flex flex-wrap gap-2">
                  <Button
                    size="sm"
                    onClick={() => selected && acceptAllSuggestions(selected)}
                  >
                    <Check />
                    Accept all ({openSuggestions.length})
                  </Button>
                  <Button
                    size="sm"
                    disabled={missingAfterSuggestions.length > 0}
                    title={
                      missingAfterSuggestions.length
                        ? `Still missing: ${missingAfterSuggestions.join(', ')}`
                        : 'Accept every suggestion, approve the photo and open the next one'
                    }
                    onClick={() =>
                      selected && acceptAllSuggestions(selected, true)
                    }
                  >
                    <Check />
                    Accept all and approve
                  </Button>
                  {/* Durante la revisione: una foto non idonea si elimina senza scendere
                    fino al pulsante Delete in fondo alla scheda. Stessa funzione:
                    conferma, impronta in excluded.json, proposte scartate. */}
                  <Button
                    size="sm"
                    variant="outline"
                    className="text-destructive"
                    onClick={() => selected && remove(selected)}
                  >
                    <Trash2 />
                    Not suitable — delete photo
                  </Button>
                </div>
              </div>
              <ul className="space-y-2">
                {openSuggestions.map((suggestion) => (
                  <li
                    key={suggestion.id}
                    className="rounded-md border bg-background p-2 text-sm"
                  >
                    <div className="flex flex-wrap items-baseline gap-2">
                      <span className="tag">
                        {suggestion.kind === 'tag' ? 'tag' : suggestion.field}
                      </span>
                      <strong className="font-medium">
                        {suggestion.value}
                      </strong>
                      <span className="text-xs text-muted-foreground">
                        {suggestion.author}
                        {suggestion.affiliation
                          ? ` · ${suggestion.affiliation}`
                          : ''}
                        {suggestion.role ? ` · ${suggestion.role}` : ''}
                      </span>
                    </div>
                    {suggestion.rationale && (
                      <p className="mt-1 text-xs text-muted-foreground">
                        {suggestion.rationale}
                      </p>
                    )}
                    <div className="mt-2 flex gap-2">
                      <Button
                        size="sm"
                        onClick={() => reviewSuggestion(suggestion, true)}
                      >
                        <Check />
                        Accept
                      </Button>
                      <Button
                        size="sm"
                        variant="outline"
                        onClick={() => reviewSuggestion(suggestion, false)}
                      >
                        <X />
                        Reject
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>

        <div className="space-y-3 rounded-md border bg-card p-3">
          {missing.length > 0 && (
            <p className="flex items-start gap-2 rounded-md bg-muted/60 p-2 text-xs text-muted-foreground">
              <AlertCircle className="mt-px size-3.5 shrink-0" />
              Missing: {missing.join(', ')}
            </p>
          )}

          <label className="field">
            <span>Title</span>
            <input
              value={selected.title}
              onChange={(event) =>
                update(selected.id, { title: event.target.value })
              }
              placeholder="e.g. Roughly coursed rubble wall with brick levelling"
            />
          </label>

          {(['element', 'technique', 'material', 'period'] as const).map(
            (field) => (
              <label className="field" key={field}>
                <span className="capitalize">{field}</span>
                {/* Testo libero con suggerimenti: il browser completa mentre
                  scrivi, ma nulla vieta di inserire un valore nuovo. */}
                <input
                  list={`vocab-${field}`}
                  value={selected[field]}
                  onChange={(event) =>
                    update(selected.id, { [field]: event.target.value })
                  }
                  placeholder={vocabularies[field][0]}
                />
                <datalist id={`vocab-${field}`}>
                  {vocabularies[field].map((option) => (
                    <option key={option} value={option} aria-label={option} />
                  ))}
                </datalist>
              </label>
            ),
          )}

          <fieldset
            className={`rounded-md border p-3 ${
              missing.includes('position')
                ? 'border-destructive/50 bg-destructive/5'
                : ''
            }`}
          >
            <legend className="px-1 text-sm font-medium">Position</legend>
            <p className="mb-3 text-xs text-muted-foreground">
              {missing.includes('position')
                ? 'Enter both coordinates to locate and approve the photo.'
                : 'The coordinates can be corrected manually if necessary.'}
            </p>
            {missing.includes('position') &&
              lastPosition &&
              lastPosition.recordId !== selected.id && (
                <Button
                  size="sm"
                  variant="outline"
                  className="mb-3"
                  onClick={() => {
                    update(selected.id, {
                      lat: lastPosition.lat,
                      lng: lastPosition.lng,
                    });
                    setPositionVersion((n) => n + 1);
                  }}
                >
                  <MapPin />
                  Use last position ({lastPosition.lat.toFixed(5)},{' '}
                  {lastPosition.lng.toFixed(5)})
                </Button>
              )}
            <div className="grid grid-cols-2 gap-2">
              <label className="field">
                <span>Latitude</span>
                <input
                  key={`${selected.id}-latitude-${positionVersion}`}
                  type="number"
                  inputMode="decimal"
                  min="-90"
                  max="90"
                  step="any"
                  defaultValue={selected.lat ?? ''}
                  placeholder="44.4949"
                  aria-invalid={
                    selected.lat === null ||
                    !Number.isFinite(selected.lat) ||
                    selected.lat < -90 ||
                    selected.lat > 90
                  }
                  onChange={(event) =>
                    update(selected.id, {
                      lat: Number.isFinite(event.currentTarget.valueAsNumber)
                        ? event.currentTarget.valueAsNumber
                        : null,
                    })
                  }
                />
              </label>
              <label className="field">
                <span>Longitude</span>
                <input
                  key={`${selected.id}-longitude-${positionVersion}`}
                  type="number"
                  inputMode="decimal"
                  min="-180"
                  max="180"
                  step="any"
                  defaultValue={selected.lng ?? ''}
                  placeholder="11.3426"
                  aria-invalid={
                    selected.lng === null ||
                    !Number.isFinite(selected.lng) ||
                    selected.lng < -180 ||
                    selected.lng > 180
                  }
                  onChange={(event) =>
                    update(selected.id, {
                      lng: Number.isFinite(event.currentTarget.valueAsNumber)
                        ? event.currentTarget.valueAsNumber
                        : null,
                    })
                  }
                />
              </label>
            </div>
          </fieldset>

          <div>
            <span className="mb-1 block text-sm font-medium">Tag</span>
            <div className="mb-2 flex gap-1">
              <input
                list="vocab-tags"
                value={tagDraft}
                onChange={(event) => setTagDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault();
                    addTag();
                  }
                }}
                placeholder="Add a tag and press Enter"
                className="h-9 min-w-0 flex-1 rounded-md border bg-background px-3 text-sm"
              />
              <Button
                size="sm"
                variant="outline"
                onClick={addTag}
                disabled={!tagDraft.trim()}
              >
                <Plus />
              </Button>
              <datalist id="vocab-tags">
                {allTags.map((tag) => (
                  <option key={tag} value={tag} aria-label={tag} />
                ))}
              </datalist>
            </div>
            <div className="flex flex-wrap gap-1">
              {[...new Set([...tagVocabulary, ...selected.tags])].map((tag) => {
                const active = selected.tags.includes(tag);
                return (
                  <button
                    key={tag}
                    type="button"
                    onClick={() => toggleTag(selected, tag)}
                    className={`rounded-md px-2 py-1 text-xs ${
                      active
                        ? 'bg-primary text-primary-foreground'
                        : 'border bg-background hover:bg-muted'
                    }`}
                  >
                    {tag}
                  </button>
                );
              })}
            </div>
          </div>

          <label className="field">
            <span>Note</span>
            <textarea
              rows={4}
              value={selected.notes}
              onChange={(event) =>
                update(selected.id, { notes: event.target.value })
              }
            />
          </label>

          <div className="flex flex-wrap gap-2 border-t pt-3">
            <Button
              size="sm"
              onClick={() => approve(selected)}
              disabled={missing.length > 0}
            >
              <Check />
              Approve
            </Button>
            <Button
              size="sm"
              variant="outline"
              onClick={() => update(selected.id, { status: 'rejected' })}
            >
              <X />
              Reject
            </Button>
            {selected.status !== 'pending' && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => update(selected.id, { status: 'pending' })}
              >
                <Undo2 />
                Return to pending
              </Button>
            )}
            <Button
              size="sm"
              variant="ghost"
              className="ml-auto text-destructive hover:text-destructive"
              onClick={() => remove(selected)}
            >
              <Trash2 />
              Delete
            </Button>
          </div>
          {missing.length > 0 && (
            <p className="text-xs text-muted-foreground">
              Approval becomes available when all required fields are complete.
            </p>
          )}
        </div>
      </div>
    </section>
  );
}
