# profiles/

Declarative configuration, versioned with the code and validated in CI.

| Directory | Contents | Schema |
| :-- | :-- | :-- |
| `ui/` | UI Profiles: one `<Class>.yaml` per Linked Art record class (spec §6.1) | `ui/_schema.json` |
| `vocab/` | Value Set definitions and slot bindings (spec §7) | `vocab/_schema.json` |
| `templates/` | Starter templates: `<Class>-<slug>.json`, the content new records start with (Phase 2 Step 2.10; [Starter templates](#starter-templates)) | checked by `lae.profiles.templates` when the API starts |
| `shapes/` | SHACL shapes (Turtle), generated from `schema/` and `ontology/` by `scripts/generate_shapes.py` (ADR-0053): one file per class; the `lae:` namespace, `lae:code`, the code ledger and authoring rules are in [`shapes/README.md`](shapes/README.md) | — |
| `ontology/` | CIDOC-CRM and the Linked Art extensions as `crom` describes them (classes, domains, ranges, the profile's cardinality), vendored for the shape generator; see [`ontology/SOURCE.md`](ontology/SOURCE.md) | — |
| `context/` | Pinned Linked Art `@context`, `v<N>.json` | — |
| `schema/` | Linked Art JSON Schema, vendored from `linked-art/json-validator` | — |

Both schemas are JSON Schema Draft 2020-12.

## Validating

```sh
uv run --project backend python scripts/validate_profiles.py
```

Exit code 0 means every file is valid. Each problem is printed as `<file>: <JSON path>: <message>`. The checks live in `lae.profiles.validation.validate_profiles_dir`, which the API also runs at startup from Phase 1:

1. Both `_schema.json` files are valid Draft 2020-12 schemas, and the definitions they share (`LangMap`, `Path`, `RecordClass`, `ValueSetId`) are identical.
2. `ui/` and `vocab/` contain only `*.yaml` files, besides `_schema.json` and dotfiles (`.yml`, `.json` profiles are rejected rather than silently skipped).
3. YAML is parsed with a safe loader that rejects duplicate keys and non-string keys.
4. Every file validates against its schema.
5. UI Profiles: `class` equals the file name stem, section ids are unique, slot ids are unique across the whole profile, and `grid_columns` name existing slots, each at most once. No slot or binding path names `id` or `type`.
6. Value Sets: ids are unique across all files, term URIs are unique within a set, every binding names a defined Value Set, and no `(class, path, value_set)` binding appears twice.
7. Once `vocab/` contains any YAML file, every `value_set` named by a UI Profile slot must be defined there. While `vocab/` is empty the check is skipped and a note is printed.
8. Once `context/` contains a pinned `@context`, every key in a slot or binding path must be a term of that context and every class filter a class term. Without a context the check is skipped and a note is printed.

## LangMap

Every human-readable configuration string (section and slot labels, help text, grid column labels, Value Set labels and scope notes, term labels and scope notes) is a **LangMap**: an object whose keys are BCP-47 language tags and whose values are strings.

```yaml
label:
  en: Type of Work
  fr: Type d'œuvre
  "no": Verkstype
```

- `en` is required. Values must contain at least one non-space character.
- Tags are written in canonical case: a 2–3 letter lowercase language, optional extended language subtags, an optional title-case script (`Hant`), an optional uppercase region or 3-digit area (`BR`, `419`), then lowercase variants, extensions, and `-x-` private use. Examples: `en`, `pt-BR`, `zh-Hant-TW`, `es-419`, `de-CH-1901`, `und`. Rejected: `EN`, `en_GB`, `en-gb`, `english`.
- Quote `"no"` (Norwegian): YAML reads a bare `no` as the boolean false, and the validator rejects it.
- Resolution at runtime follows spec §6.7: user preference, then localStorage, then `Accept-Language`, then `en`.

## Path syntax

Slot `path`s and binding `path`s use one syntax. The Python path operations (`lae.projection.ops`, Step 1.4) and their TypeScript mirror (`frontend/src/crdt/paths.ts`, Step 1.17) implement it. `lae.profiles.paths.parse_path` parses it.

### Grammar

```abnf
path     = segment *( "." segment )
segment  = key [ "[" class "]" ]
key      = %x61-7A *( %x61-7A / DIGIT / "_" )   ; a-z, then a-z 0-9 _
class    = %x41-5A *ALPHA                        ; A-Z, then A-Z a-z
```

The same grammar as a regular expression (used verbatim in both schemas and as `lae.profiles.paths.PATH_PATTERN`):

```
^[a-z][a-z0-9_]*(?:\[[A-Z][A-Za-z]*\])?(?:\.[a-z][a-z0-9_]*(?:\[[A-Z][A-Za-z]*\])?)*$
```

- A **key** is a Linked Art JSON-LD property name exactly as it appears in a record: `identified_by`, `produced_by`, `begin_of_the_begin`. Paths never name `id` or `type` (the validator rejects them), and the grammar excludes `_label` and other `_`-prefixed keys.
- A **class filter** `[Class]` keeps only entries whose `type` is exactly `Class`. It is a string comparison: `[Type]` does not match a `Material`.
- There are no positional indexes (`[0]`), wildcards, brace sets (`{a,b}`), entry keys, quoting, or whitespace.

### Reading

Evaluate a path against a record as follows:

1. Start with the record itself as the only current value.
2. For each segment, replace every current value with what its `key` holds: nothing if the value is not an object or the key is absent; each element, in order, if the key holds an array; otherwise the single object or scalar it holds.
3. If the segment has a class filter, drop every value that is not an object whose `type` equals the class.
4. The values left after the last segment are what the path addresses, in document order, concatenated across parents.

In the Y.Doc (decisions B2, B3; ADR-0018) the items of an array are entries in the `Map` of the object that has the property, under the entry key `JSON.stringify([property, item key])`, where the item key is the internal node IRI or target URI; each entry carries `_order`. Evaluation visits the entries sorted by `_order`, then entry key, which is the order the projected JSON-LD array has.

Examples against the linked.art Mona Lisa example (`docs/example/object/0.json`):

| Path | Addresses |
| :-- | :-- |
| `identified_by[Name]` | the three `Name` nodes |
| `identified_by[Name].content` | `"Mona Lisa"`, `"La Joconde"`, `"La Gioconda"` |
| `identified_by[Identifier].content` | `"INV. 779"` |
| `classified_as` | the two `Type` references (Painting, Artwork) |
| `dimension.unit` | two `MeasurementUnit` references |
| `produced_by.timespan.begin_of_the_begin` | one `xsd:dateTime` string |
| `identified_by[Name].part[Name].classified_as` | name-part types on a `Person` (spec §7.2) |

### Writing

- A write goes through a single chain of nodes: every segment before the last must address at most one node. A path such as `identified_by[Name].content` is ambiguous for writing on a record with two Names. One entry of a multi-valued collection is identified by its entry key, passed next to the path and never encoded in it, as in `remove_entry(doc, path, key)`; to write inside one entry, pass its map as the operation's `base` and a path relative to it. The exact behaviour of every operation is rules R20–R25 of `docs/spikes/S3-projection.md`; they reject a write path that names `id` or `type`.
- A missing intermediate node is created with `type` set to the segment's class filter if it has one, otherwise to the class the Linked Art model gives the property's range (`produced_by` → `Production`, `timespan` → `TimeSpan`; the full list is `lae.projection.rules.SINGLE_VALUED_CLASSES`). Those properties are created single-valued; any other missing intermediate is created as an array entry. A profile path that would need to create an intermediate with no such class (for example `part`) carries a filter: `produced_by.part[Production]`.
- A new entry added through a filtered last segment takes the filter as its `type`: adding to `identified_by[Identifier]` creates `{"type": "Identifier", ...}`.

## UI Profiles

```yaml
class: HumanMadeObject        # a Linked Art record class; equals the file name stem
version: 1                    # integer, bump on slot changes
sections:
  - id: identification        # lower snake_case, unique in the profile
    label: {en: Names and Identifiers}
    advanced: false           # optional, default false: whole section behind "Add details"
    slots:
      - id: title             # lower snake_case, unique across the whole profile
        label: {en: Title}
        help_text: {en: ...}  # optional
        path: identified_by[Name]
        widget: langtext
        value_set: vocab:work_title_types   # optional; required for classification
        multiple: true        # ordered collection rather than at most one value
        required: true        # UI hint; publish-blocking rules live in SHACL
        advanced: false       # slot behind "Add details"
grid_columns:                 # optional; default is every non-advanced slot in form order
  - slot: title
    label: {en: Title}        # optional; defaults to the slot label
```

`entity_ref` slots must list `allowed_classes` (record classes a reference may point at; autocomplete `types` and drag-and-drop targeting use it). `PropositionalObject`, an abstract work such as the concept of an exhibition, is a record class since issue #208 (ADR-0066; before, issue #205 allowed it only as a link to a pasted URL). No other widget takes `allowed_classes`. "Create new …" is offered only for the allowed classes that have a UI Profile here (`GET /api/profiles`); a pasted `http(s)` URL is offered as "Link to … as <class>" for every allowed class (ADR-0043). For an `entity_ref` slot `multiple: false` means the property holds one reference object (`part_of` and `current_location` of an object), so it must match the model: `backend/tests/profiles/test_schema_coverage.py` checks it for top-level properties.

### Common sections first

Every profile starts with the same visible sections, in this order (ADR-0076), so that what every record can have is always in the same place:

| | Section id | Label | Slots |
| :-- | :-- | :-- | :-- |
| 1 | `identification` | Names and Identifiers | the name or title first, then `identified_by[Identifier]` |
| 2 | `about` | Statements | `referred_to_by[LinguisticObject]` |
| 3 | `classification` | Classifications | every `classified_as` slot |
| 4 | the class's own | its own, for example Production, Authorship, Life, Extent | the event the entity began with; for an activity or a period, its date and place. Left out where the class has no visible one (Place, Type) |
| 5 | `digital` | Images and Web Pages ("Web Pages" for a VisualItem) | `representation[VisualItem]`, `subject_of[LinguisticObject]` |

Then come the other sections of the class, and the `advanced` ones last; in `HumanMadeObject` the very last is Ownership and Location. `backend/tests/profiles/test_section_order.py` enforces this; a new profile names its beginning event there.

### Every property of the model has a slot

Every top-level property that the vendored JSON Schema (`schema/`, `lae.validation.schema_map`) allows on a profiled class is the first key of some slot path, except `@context`, `id`, `type` and `_label`, which the system writes (owner decision on issue #175, ADR-0043). `backend/tests/profiles/test_schema_coverage.py` fails when a schema property has no slot; its `NOT_SLOTS` is the documented allow-list. The core slots and the common sections are ordinary; the others are in `advanced` sections behind "Add details". A new profile must cover its class in the same way. `Activity` is validated by two schemas, `provenance.json` for a provenance event (typed Provenance Activity, aat:300055863) and `event.json` for any other activity; its one profile covers the properties of both (issue #209, ADR-0064); its Exhibition section serves exhibitions (issue #208, ADR-0066).

### What a slot path points at, per widget

| Widget | The slot path addresses | The widget edits, relative to each addressed value | `value_set` governs |
| :-- | :-- | :-- | :-- |
| `text` | string literals | the string; a path ending in `content` (a text's own content, a `Y.Text`) is a text area (issue #204) | — |
| `langtext` | `Name` or `LinguisticObject` nodes, e.g. `identified_by[Name]` | `content` (a `Y.Text`), `language`, `classified_as`; for a `Name`, its parts (`part[Name]`: `content` and `classified_as`; "Add name part" adds `{type: Name, content: ""}`), shown where a Value Set is bound at `<slot path>.part[Name].classified_as` (Person: `vocab:person_name_parts`) or the name has parts (issue #199) | the nodes' `classified_as`; the parts' type through the bindings of `<slot path>.part[Name].classified_as` |
| `edtf` | one `TimeSpan` node, e.g. `produced_by.timespan` | `begin_of_the_begin`, `end_of_the_begin`, `begin_of_the_end`, `end_of_the_end`, and the display label `identified_by[Name].content` | — |
| `entity_ref` | references to records of `allowed_classes`, e.g. `produced_by.carried_out_by` | the reference set (keyed by target URI) | optional; narrows the picker |
| `classification` | `Type` (or subclass) references, e.g. `classified_as`, `made_of` | the references the Value Set claims | the references themselves |
| `dimension` | `Dimension` nodes, e.g. `dimension` | `value`, `unit`, `classified_as`, and the part measured: `assigned_by[AttributeAssignment].classified_as` (the first choice creates the assignment; clearing it removes an assignment that holds nothing else; issue #240). Below them, the Dimensions statements of the entity that has the dimensions (`referred_to_by[LinguisticObject]` typed aat:300435430, or a type whose `equivalent` is that); "Add" creates one typed Dimensions statement. They are also listed by the Statements slot | the nodes' `classified_as`; the unit through the bindings of `<slot path>.unit`; the part measured through the bindings of `<slot path>.assigned_by[AttributeAssignment].classified_as` (`vocab:dimension_parts`) |
| `identifier` | `Identifier` nodes, e.g. `identified_by[Identifier]` | `content`, `classified_as`, and on `identified_by` (not on `contact_point`) who assigned it: `assigned_by[AttributeAssignment].carried_out_by`, a Group or Person (the first pick creates the assignment; removing its last agent removes an assignment that holds nothing else; issue #239) | the nodes' `classified_as` |
| `statement` | `LinguisticObject` nodes, e.g. `referred_to_by[LinguisticObject]` | `content`, `language`, `classified_as` | the nodes' `classified_as` |
| `wkt` | one WKT string, e.g. `defined_by` | the string, as one last-writer-wins value | — |
| `production` | one `Production` or `Creation` node through a single-valued property: `produced_by`, `created_by` (issue #236) | the contributors, each a `part` of the same class with `classified_as` (role), `carried_out_by` (Person or Group), `influenced_by` ("after") and `referred_to_by[LinguisticObject]` (attribution statement, typed Creator Description when added); `technique`, `during`, `referred_to_by[LinguisticObject]` (typed Production Statement when added). Every contributor is written as a part, even one with no role; agents directly on the node (`produced_by.carried_out_by`, the shape written before) are shown as contributors and become parts at the first edit of the contributors, in the same undo step. Date and place are `edtf` and `entity_ref` slots of their own (`produced_by.timespan`, `produced_by.took_place_at`). After the contributors, the uncertain and former attributions (ADR-0067): the node's `attributed_by[AttributeAssignment]`, each with its qualifier (`classified_as`, a select of `vocab:attribution_qualifiers`, named, not bound), the people or groups of the part it assigns (`assigned[<class>].carried_out_by`; or its `assigned` references when its `assigned_property` is `carried_out_by`), who made it (`carried_out_by`), when (`timespan`) and statements (typed Creator Description when added); "Add uncertain or former attribution" writes one typed Possibly by with `assigned_property: part` | the parts' `classified_as`, through the slot's `value_set` or the bindings of `<slot path>[<class>].part[<class>].classified_as` (`vocab:production_roles`) |
| `event` | embedded event nodes: one through a single-valued property (`destroyed_by`, `created_by`) or a list with a class filter (`changed_ownership_through[Acquisition]`, `used_for[Activity]`, `attributed_by[AttributeAssignment]`) | `classified_as` (concept references), `timespan`, `took_place_at`, and, where the schema allows them for the node's class, `carried_out_by`, `transferred_title_from`, `transferred_title_to` (`Acquisition`), `diminished` (`PartRemoval`), `identified_by[Name]` (display name), `assigned_property` (a select of the properties the vendored JSON Schema allows on the class of the node that has the assignment, `frontend/src/widgets/schemaProperties.json`, generated by `scripts/generate_schema_properties.py`; owner decision A3, ADR-0067) and `assigned` (references, plus the people or groups of an assigned `Production` or `Creation` when the property is `produced_by`, `created_by` or a production's `part`) (`AttributeAssignment`); a `Formation` also has `influenced_by` ("Workshop, studio or followers of", the linked.art "workshop of" pattern); a `Right` (`subject_to[Right]`, issue #204) has only `classified_as`, `identified_by[Name]` (its display name, the first name as one text field: clearing it removes the name; issue #205) and `possessed_by`; an `Encounter` (`encountered_by[Encounter]`, issue #198) lists `took_place_at` first, labelled as its find spot, then who found or collected it, its date and its type, and its add button reads "Add find spot or collecting event"; a single `Birth`, `Death`, `Formation` or `Dissolution` (`born`, `died`, `formed_by`, `dissolved_by`; issues #199, #200) lists its date first, then its place, a formation's `carried_out_by` ("Formed by"), then its type; the table is `frontend/src/widgets/events.ts` | the nodes' `classified_as`, through the slot's `value_set` or the bindings of `<slot path>.classified_as` (the classification cards, routed on that path); without one the type is a concept search |
| `digital_object` | `VisualItem` nodes (`representation[VisualItem]`) or `LinguisticObject` nodes (`subject_of[LinguisticObject]`) | of the `DigitalObject` under `digitally_shown_by` / `digitally_carried_by`: `access_point` (the web address, first reference), `identified_by[Name]` (first name, the title), `format`, `classified_as`, `conforms_to` (first reference: a select of `vocab:digital_standards`, named, not bound, or any web address; issue #206), and for a `VisualItem` the IIIF image service, `digitally_available_via[DigitalService].access_point` (first reference; the first write gives the service the standard `http://iiif.io/api/image`; clearing it removes a service that holds nothing else). In the editor a new web address of a digital object without a standard or service is looked up (`POST /api/introspect`); a IIIF manifest or image service adds what the object lacks, as a drop would | the digital object's `classified_as`, through the slot's `value_set` or a binding of `<slot path>.<carrier>[DigitalObject].classified_as`; without one the type is a concept search |
| `publication` | `Activity` nodes a text is `used_for`: `used_for[Activity]` (issue #204) | each activity's `carried_out_by` (Person or Group; the Publisher of a publication), `timespan` (as the `edtf` widget writes it), `took_place_at` and `classified_as`. An activity typed Publishing (aat:300054686), or typed with a concept that names it as an `equivalent`, is a publication; "Add publication" adds `{type: Activity, classified_as: [Publishing]}` in one write, "Add other activity" an untyped one. Other properties of an activity are kept | the activities' `classified_as`, through the slot's `value_set` (`vocab:activity_types`) or the bindings of `<slot path>.classified_as` |
| `language` | `Language` references: `language` (issue #204) | the reference set: an AAT language from the table of `frontend/src/widgets/languages.ts`, chosen by its name; others are shown by label and kept | — |
| `provenance` | the parts of a provenance event: `part` (issue #209) | each part by its class: an `Acquisition`'s `transferred_title_of` (HumanMadeObject), `transferred_title_from`, `transferred_title_to`, `carried_out_by` (Person or Group) and `classified_as`; a `Payment`'s `paid_amount` (one `MonetaryAmount`: `value`, and `currency` from `vocab:currencies`, named, not bound; the first write creates it, clearing leaves no empty amount), `paid_from`, `paid_to` and `classified_as`; a `TransferOfCustody`'s `transferred_custody_of`, `_from`, `_to`, `carried_out_by` and `classified_as`. "Add acquisition", "Add payment" and "Add transfer of custody" each add an empty part in one write. Other parts (`RightAcquisition`, `Move`, a promise) are listed by class and kept. On an activity not typed Provenance Activity the parts are not offered; "Make this a provenance event" adds the type | the parts' `classified_as`, through the slot's `value_set` (`vocab:provenance_part_types`) or the bindings of `<slot path>.classified_as` |
| `exhibition` | the sets of objects an exhibition shows: `used_specific_object[Set]` (issue #208) | also the record's `influenced_by[PropositionalObject]` (the exhibition concept) and `classified_as`, as references. On an activity typed Exhibition (aat:300054766) or Exhibition at Several Venues (aat:300054773): the concept and the objects as reference fields, with links to local records (a set also to its members in the Grid); "Create exhibition concept" and "Create set of exhibited objects" create the record (`POST /api/records`) and add the reference in one write. An exhibition at several venues lists its venues (backlinks `part_of`) and "Add venue" creates one `part_of` it; nothing is written into another record. Otherwise "Make this an exhibition" adds the type | — |
| `professional_activity` | `Activity` nodes a person or group `carried_out`: `carried_out[Activity]` (issues #199, #200) | every activity. One typed Professional Activities (aat:300393177), or with a concept that names it as an `equivalent`, is a professional activity: its `timespan` ("Active", as the `edtf` widget writes it), `took_place_at` ("Active in") and `classified_as`; any other activity has the `event` widget's fields. "Add professional activity" adds `{type: Activity, classified_as: [Professional Activities]}` in one write, "Add other activity" an untyped one. Other properties of an activity are kept | the activities' `classified_as`, through the slot's `value_set` (`vocab:activity_types`) or the bindings of `<slot path>.classified_as` (`vocab:occupation` too) |
| `typical_member` | the typical members of a set, descriptions embedded in it: `members_exemplified_by` (issue #203) | for a work (an object; a text, image, abstract work, digital object or set), `classified_as` (the cards of `vocab:type_of_work`, routed on `<slot path>.classified_as`) and its making, `produced_by` for an object or `created_by` for the others: `timespan` (as the `edtf` widget writes it), `took_place_at`, and the contributors as the `production` widget edits them (`vocab:production_roles`). "Add typical object" adds `{type: HumanMadeObject}` in one write. A member of another class shows its class; a reference to a record is shown by name and can be removed; every other property is kept | — (the Value Sets are named by the widget, not bound) |

**The parts of a single event slot** (issues #199, #200; `lae.profiles.event_parts`, `frontend/src/editor/eventParts.ts`). An `event` slot with `multiple: false` whose path is one single-valued event property (`born`, `died`, `formed_by`, `dissolved_by`, `destroyed_by`) also stands for derived slots that are never written in a profile: `<id>_date` (`edtf` on `<path>.timespan`), `<id>_place` (`entity_ref`, `Place`, several, on `<path>.took_place_at`) and, for a class with `carried_out_by` (`Formation`), `<id>_agents` (`entity_ref`, `Person` or `Group`, several, on `<path>.carried_out_by`). `grid_columns` and CSV import mappings may name them (Person's `birth_date`); a dropped place or agent goes to them; no slot may take their ids.

Several `classification` slots may share one path; they partition its values by Value Set (Type of Work, Style, and Shape all live in `classified_as`). A value goes to the card of the first Value Set that has it as a member (`entity_labels.vocab_ids`), else as a listed term, else (rule sets) by one of the rule's metatypes (decision C11, ADR-0041). Values that no card takes are shown in the Other Classifications bucket and are never dropped (decision C5). Sub-fields that need their own Value Set, such as a dimension's `unit`, find it through the binding for `<slot path>.unit`.

## Value Sets and bindings

Any YAML file in `vocab/` may hold `value_sets`, `bindings`, or both.

```yaml
value_sets:
  - id: vocab:identifier_types          # vocab:<snake_case>, unique across all files
    version: 1                          # integer, bump on every change
    label: {en: Identifier types}
    scope_note: {en: ...}               # optional
    mode: enumerated                    # enumerated | rule
    enforcement: strict                 # strict | extensible | advisory
    terms:                              # required for enumerated; list order is position
      - uri: http://vocab.getty.edu/aat/300312355
        label: {en: Accession Number}   # optional curated label
        scope_note: {en: ...}           # optional
        is_default: true                # optional, default false
        deprecated: false               # optional, default false; a deprecated term is never default
        flags: {unique: true}           # optional; unique identifier types are cleared on clone
  - id: vocab:type_of_work
    version: 1
    label: {en: Type of Work}
    mode: rule
    enforcement: extensible
    rule:                               # required for rule; all four keys, [] for none
      metatype_uris: [http://vocab.getty.edu/aat/300435443]
      broader_roots: []
      exclusions: []
      classes: []                       # Type | Language | Material | MeasurementUnit | Currency
    # terms: optional for rule sets; when present it is the pinned shortlist
bindings:
  - class: HumanMadeObject
    path: classified_as
    value_set: vocab:type_of_work
    enforcement: advisory               # optional; overrides the set's level for this binding
```

When `terms` is present it must be non-empty. URIs are absolute `http(s)` IRIs; prefixed names such as `aat:300404670` are rejected. A rule set needs at least one non-empty `metatype_uris`, `broader_roots`, or `classes`.

Enforcement compiles into validation (spec §7.3): `strict` is a violation that blocks publish, `extensible` a warning, `advisory` info.

A binding's `path` addresses the URI values being checked. For a `classification` slot it equals the slot path. For node widgets it is the slot path plus `.classified_as` (`identified_by[Name].classified_as`, `dimension.classified_as`) or another reference key (`dimension.unit`). Several Value Sets may bind to the same `(class, path)`: Gender, Occupation, and Nationality all bind to `Person` `classified_as` (spec §7.2). See `docs/questions.md`, Step 0.12, for how that interacts with Step 2.1's table constraint.

### Import and export (Phase 2, Step 2.1)

`lae vocab import` loads every file in `profiles/vocab/` (or `--dir DIR`) into the registry; `lae vocab export DIR` writes the registry back. Import validates every file first and writes nothing if one is invalid. It upserts: a Value Set in the files is created or replaced (its `terms` are the full ordered list), a binding is created or gets the file's `enforcement`; Value Sets and bindings that exist only in the database are kept, so one file can be imported on its own. Export writes one `<name>.yaml` per Value Set `vocab:<name>`, holding the set and the bindings that name it, plus `_schema.json`, keys in schema order, `en` first in every LangMap, and optional values that are absent or false left out. The files here are kept in exactly that form, so an import followed by an export reproduces this directory byte for byte; write new files the same way (or export them) and keep comments out of them, since export does not keep comments.

### Mapping to the vocabulary tables (Phase 2, Step 2.1)

| YAML | Table column |
| :-- | :-- |
| `value_sets[].id`, `label`, `scope_note`, `mode`, `enforcement`, `version` | `vocabularies` columns of the same names |
| `value_sets[].rule` | `vocabularies.rule` (JSONB with the same four keys) |
| `terms[]` list order | `vocabulary_terms.position` |
| `terms[].uri`, `is_default`, `deprecated`, `scope_note` | `vocabulary_terms` columns of the same names |
| `terms[].label` | `vocabulary_terms.label_override` |
| `terms[].flags` | `vocabulary_terms.flags` (created by migration `0010`; Step 2.10 reads `unique`: a clone drops identifiers of those types) |
| `bindings[].class`, `path`, `value_set`, `enforcement` | `slot_vocabulary_bindings.entity_class`, `property_path`, `vocabulary_id`, `enforcement` (absent = null = inherit) |

## Starter templates

`templates/<Class>-<slug>.json` (Phase 2 Step 2.10) is the content one or more new records start with, for repetitive cataloguing. The "New record" dialog lists them under their class (`GET /api/templates?class=`); choosing one creates its records with `POST /api/records/from-template/{name}`, each a never-published record with a draft, through the same code as `POST /api/records`. The name is the file name without `.json`: a record class, a hyphen, and lower-case words joined by hyphens.

```json
{
  "label": {"en": "Object and its visual content"},
  "description": {"en": "..."},
  "records": [
    {"type": "VisualItem", "identified_by": [{"type": "Name", "content": ""}]},
    {
      "type": "HumanMadeObject",
      "identified_by": [{"type": "Name", "content": ""}],
      "shows": [{"id": "lae-template:0", "type": "VisualItem"}]
    }
  ]
}
```

- `label` (required) and `description` (optional) are LangMaps.
- `records` are created in order. Each is Linked Art JSON-LD with a `type` that is a record class, and no `@context`, `id`, `_label` or node `id`s (creation writes them). The **last** record is the one the editor opens; its `type` is the file name's class.
- `{"id": "lae-template:<n>", ...}` refers to the `n`-th record of the same template and becomes its new URI. The opened record refers to the others, so they are its dependent stubs and are published with it in one bundle.
- A `Name` at the root of `identified_by` with `"content": ""` is a title to fill in: the request's optional `title` is written into every such name of every record. Other values left empty (an identifier's `content`, a dimension's `value`) are for the cataloguer to enter; validation shows them until they are entered. A template adds no other diagnostic: once its blanks are filled in, its records validate without any (`backend/tests/profiles/test_templates.py`).
- The API checks every file when it starts and does not start with a bad one.
