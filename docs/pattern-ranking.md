# Pattern widgets: ranking (owner question A2)

**Owner decisions (2026-12-03):**
1. **The order stands.** Provenance stays in Wave 3.
2. **A single artist is always written as a `part`** of the production (or creation), even with
   no role. This keeps adding a second artist or a role from restructuring the record. The
   widget must still read the `produced_by.carried_out_by` shape that the Creator slot wrote
   before.
3. **No default assigner from an installation setting.** The assigning institution is entered
   per identifier.

Drafted 2026-12-02. This proposes which linked.art patterns get a dedicated editor widget first
(epic #197, owner decision A1: curated pattern widgets first, then a schema-driven editor for the
long tail). It is for discussion: reorder freely.

## Evidence

- **Documentation:** the section headings of `linked.art/docs/model/**`, and the 211 example
  records in `tests/corpus/linkedart/`.
- **Existing data: LUX.** A sample of every 300th line of the 24 files in the full LUX export:
  146,716 records (52,074 LinguisticObject, 49,176 HumanMadeObject, 17,993 Person, 17,812
  DigitalObject, 3,309 Group, 1,936 Place, 1,662 Type, 1,101 VisualItem, 1,030 Set, 573
  Activity, 44 Period). The HumanMadeObjects are split by the institution that assigned their
  identifier:
  - **art:** YUAG and YCBA, n = 1,007;
  - **natural history:** the Peabody, n = 7,647;
  - **library and archives:** n = 40,522.
- **Existing data: institutional.** The 33 YCBA and YUAG records in `tests/corpus/institutional/`.
  They have the same shapes as their LUX versions.

A percentage is the share of records of that class (or subset) that contain the path at least
once. LUX reflects what the Yale units export today, so patterns that institutions rarely publish
in structured form (provenance, exhibitions) score low there even though the docs give them a lot
of space.

## Already covered: no new widget needed

| Pattern | Data | Editor today |
| :-- | :-- | :-- |
| Typed statement (`referred_to_by` + type) | 100% of art objects (credit line 95%, medium 70%, dimensions 66%, provenance 52%) | `statement` widget |
| Classification with metatype ("Type of Work") | 100% of art objects | `classification` cards |
| Web page and image (`subject_of` / `representation` → DigitalObject) | 99.6% / 84.5% of art objects | `digital_object` widget |
| Current owner, custodian, location | owner 95% of art objects | `entity_ref` slots |
| Place hierarchy and geometry | `part_of` 80%, `defined_by` 65% of Places | `entity_ref` and `wkt` |
| Concept `broader` | 58% of Types | `entity_ref` |

## Proposed order

### Wave 1: building blocks that today's editor gets wrong or cannot express

1. **Production / Creation with contributors.** Each contributor is a `part` with a role, an
   agent, and optionally an attribution statement or a qualifier ("after", `influenced_by`). The
   whole activity also has a date, place, technique, period (`during`) and a production
   statement.
   - **Data, art objects:**
     - `produced_by.part`: 82%;
     - a role on the part: 80% (Artist, Primary Artist, Maker, after, Manufacturer, Print made
       by, …);
     - the part's agent: 73% Person, 10% Group;
     - a statement on the part: 59%;
     - date 98%, place 49%, production statement 61%, technique 24%, period 21%.
   - **The editor writes the shape that real data almost never uses.** `produced_by.carried_out_by`
     with no `part` appears on only **0.3%** of art objects, yet the editor's Creator slot writes
     exactly that, with no role.
   - **The same pattern in other classes** (one widget serves them all):
     - LinguisticObject: `created_by.part` 90%, author 75%;
     - VisualItem: `created_by.part` 31%.
   - **Docs:** the Production page (multiple artists with roles, unknown artist, attribution
     qualifiers, production by removal) and the Document page (creation).

2. **Identifier with the institution that assigned it** (`assigned_by.carried_out_by`).
   - **Data:**
     - art objects: 100%, with the assigning Group on 95%;
     - library objects: 99.5%;
     - LinguisticObject: 96%;
     - Set: 98%.
   - **Gap:** the `identifier` widget edits only the content and the type, with no assigner.
   - **Suggestion:** an installation setting gives the default assigning institution.

3. **Dimension with what was measured, and the dimensions statement.**
   - **Data:**
     - art objects: type, value and unit on 82%;
     - **the measured part (`assigned_by.classified_as`: overall, sheet, image, platemark,
       framed): 65%**;
     - a Dimensions statement: 66%;
     - natural-history specimens: dimensions on 100%.
   - **Gap:** the `dimension` widget has value, unit and type only.
   - **Docs:** the Physical page (dimension statement, display labels, measurement of object
     features).

### Wave 2: common in data; classes without a profile, or partly covered

4. **Publication of a text** (`used_for` an Activity classified as publishing, with date,
   place and publisher), together with the text's language and subjects (`about`).
   - **Data, LinguisticObject:** publication 85%, date 79%, place 80%, language 67%, `about` 68%.
   - **Gap:** LinguisticObject has no profile yet (#204). Authorship comes from item 1.
5. **Encounter: find spot or collecting event** (place, collector, date).
   - **Data, natural history:** encounter 89%, its place 89%, date 38%, collector 37%.
   - **Docs:** provenance/encounters; "Discovery versus Production" on the Production page.
   - **Gap:** the existing `event` widget already edits type, date, place and actors, so this
     may only need a preset.
6. **Depiction: the visual content of an object.** The object `shows` a VisualItem, and that
   VisualItem has subjects (`represents`, `about`), image rights and a creation.
   - **Data:**
     - art objects: `shows` 95%;
     - VisualItem: rights (`subject_to`) 86%, creation parts 31%, `about` 13%, `represents` 8%.
   - **Gap:** VisualItem has no profile (#205).
   - **Docs:** the Aboutness page (depiction, unidentified instances, subject, style,
     inscriptions).
7. **IIIF manifests and images** (`conforms_to`). Data: 7.5% of art objects. The
   `digital_object` widget lacks it.

### Wave 3: much space in the docs, little in today's data

The data cannot rank these, because the Yale units do not export them in structured form.
They are where the editor would let institutions publish more than they publish today.

8. **Provenance event: acquisition, with an optional payment.**
   - Acquisition: from, to, object, date, place.
   - Payment: amount, currency, payer, payee.
   - Then transfer of custody; after that auctions, promises and rights.
   - **Docs:** 9 pages. In the 36 example Activities, Acquisition parts appear in 28%, Payment in
     11%, TransferOfCustody in 14%, RightAcquisition in 11%.
   - **Data:** structured provenance is 0% of the LUX art sample; 52% of art objects have a
     Provenance statement in text.
9. **Exhibition with venues and objects.**
   - **Docs:** the Exhibition page (multiple venues, concept versus activity, exhibited objects as
     a Set).
   - **Data:** the YUAG exhibition records in the institutional corpus; few in the LUX sample.
10. **Uncertain or changing attribution** (AttributeAssignment). The Assertion page and
    Production's "Attribution Qualifiers". Data: `influenced_by` on 8.8% of art objects;
    qualified attributions 0.1%.
11. **Birth and death; formation and dissolution** as one date-and-place widget.
    - **Data:** Person born 23%, died 11%; Group formed 11%. The LUX persons are mostly library
      authorities, with few dates.
    - **Gap:** separate date and place slots already exist, so this is low priority.
12. **Professional activity** (Person 3.8%, Group 5%) and **Group membership** (Person 11.5%).
13. **Set with a prototypical member** (`members_exemplified_by`: 28% of Sets).
14. **Name parts** (0.7% of persons), **Period with extent** (84% of Periods have a timespan;
    the `event` widget covers it), **condition assessment and conservation** (a docs page; no
    data).

## Questions for the owner

1. **Is the order right?** Above all: should provenance (8) move up into Wave 1 or 2, given that
   the editor is meant to produce richer data than today's exports?
2. **A single artist with no role:** write `produced_by.carried_out_by` (the docs' base pattern)
   or always a `part`? Today's institutional data always uses parts. The editor could show one
   widget and choose the shape on save. Suggestion: always a part, so that adding a second artist
   or a role later does not restructure the data.
3. **Default assigner for identifiers:** take it from an installation setting (e.g. "Yale
   University Art Gallery")?
