# Ka’agu editorial evidence policy

The canonical ReaderProfile, 07020e0 information-value policy, tie resolution, and substitution policy remain unchanged. The source expansion repairs the ERIC Boolean token, adds two configured PLOS Atom feeds, and adds explicit lexical aliases in Ka’agu's existing profile matcher; it does not add profile interests, weights, provider bonuses, quotas or ranking changes.

## Evidence and composition

- Assess exact reader-visible supplied content, including leads and abstracts. Research provenance remains metadata; it does not establish information value.
- Substantial evidence requires a supplied method plus finding, concrete implementation plus constraint, sourced scientific interpretation with a limitation, an independently attributed comparison with a finding, or existing qualified civic consequences.
- Each evidence dimension contributes once; protected examples retain every affirmative sentence. More sources, longer abstracts and repeated mentions do not add evidence dimensions. Pending/absent results and future promises are not findings. Null experimental findings remain valid.
- Preserve the existing repetition downgrade for news without separate scientific/comparative/civic substance. Research abstracts remain intact.
- Profile fit and the Kagi newsworthiness prior remain primary. Equal-fit candidates use evidence level/dimensions, then a digest of reader-visible content; provider insertion order is not a tie-breaker.
- A higher-tier replacement must add evidence without dropping an existing role and retain the earlier affirmative evidence examples. Weak incidental specifications can be traded for paired findings; the report explicitly includes the outgoing visible information. This is a conservative tradeoff, not proof that nothing valuable was lost.
- Shared-interest and exact-evidence diagnostics are non-binding. A shared robotics interest is not proof of redundant mechanisms or findings. No provider/topic quotas, diversity bonuses or lower time targets were added.

## Limits

English lexical cues identify evidence roles; they do not verify claims or establish scientific/journalistic quality. Qualitative research may be missed, marketing can imitate research language, and exact evidence preservation can block a sensible substitution. Preserve claim attribution. Extend the detector only against observed cases and synthetic regression tests. Genuine distinctions between seven robotics papers can coexist with an overwhelming reading experience; diagnostics do not solve that judgment problem.

## Profile and acquisition audit

The profile retains engineering/body interfaces, software/OSS/AI, evidence-oriented education, design/craft/art, philosophy/psychology, broad science/health/culture, and useful Prishtina/Kosovo information. Commit `74a8e15` broadened those interests and reduced generic hardware emphasis. `636d379` intentionally made child development and screen-use contextual under education/psychology; they were not accidentally lost.

The October 9–12 captures establish different failure modes:

| Interest family | Canonical representation | Observed limitation |
|---|---|---|
| Robotics/body/rehabilitation/mechanisms | Mostly specific weight 3; control 2 | Dominant acquisition. Narrow aliases can miss specific mechanisms while generic robotics matches. |
| Bioinformatics/biology/unusual science | Bioinformatics 3; science 3 | Exceptional genome coverage on Oct9; no bioinformatics matches afterward. |
| Software/OSS/practical AI | Specific weights 3; Linux/OSS, technology and AI corpus | Substantive implementations could be displaced by automatic research tiers; ordinary product coverage still needs filtering. |
| Education/agency/critical thinking | Numerous specific interests 3; motivation 2; education 3 | No specific matches in these four mornings. ERIC responses explicitly contain zero results; no normalization loss is shown. |
| Design/interfaces/tactile/physical computing/art | Design/interfaces/computing 3; technical art 2; culture 2 | Sparse interfaces/design matches, often budget-excluded; no tactile/physical/technical-art/lab matches. |
| Philosophy/psychology/intellectual work | Philosophy/psychology 2 | No philosophy matches. Robot perception/behavior vocabulary can produce incidental psychology matches. |
| Hardware/architecture | Mostly weight 1; 3D technology 2 | Deliberately lower priority; semantic false positives and sparse real hardware evidence. |
| Local civic/university/maker/culture/opportunities | Explicit location, local appetite 3, fourteen useful categories | Kosovo capture supplies civic politics but not reliable university, workshop, maker or cultural opportunities. Cross-batch repeated-event identity remains separate work. |

### Implemented discovery repairs

- ERIC Boolean filters now send Solr's `peerreviewed:T`; publication years remain bounded to the existing two-year window. The normalized record keeps supplied authors, abstract, publication-year precision, record-created/indexing dates, abstractor and any record rights/license fields. Missing license metadata stays `not_established`; API access is not treated as a blanket abstract reuse license.
- The provider-neutral supplemental snapshot now captures up to 30 recent entries from [PLOS Biology Atom](https://journals.plos.org/plosbiology/feed/atom) and [PLOS Computational Biology Atom](https://journals.plos.org/ploscompbiol/feed/atom). It preserves supplied abstracts, title, authors, journal, DOI, source URL, publication date precision, categories, and feed license metadata. Exact DOI matches between PLOS and PubMed are merged without combining abstracts; the selected source's original wording and all provenance remain. PLOS article attribution is visible in the EPUB; publisher default CC BY is explicitly marked as subject to article-specific exceptions. Do not copy figures, images, supplementary files or full article text from the feeds.
- Matcher aliases normalize case and Unicode dash variants for EMG/electromyography, EEG/electroencephalography, HMI/human-machine interface, actuator/actuation, project-based/hands-on/self-directed learning, tactile/tangible computing, and physical computing/creative technology. EMG, EEG, HMI, actuation and creative-technology abbreviations/phrases require contextual terms; broad robot behavior/perception remains insufficient for psychology. Child development and screen use remain contextual, as documented above.

### Remaining acquisition gaps and next step

ERIC plus the PLOS family broadens education and biology/cognition discovery, but does not add sources for philosophy, visual/technical art, inventive OSS, or Kosovo universities, makers, culture and opportunities. The next smallest experiment should be one bounded Hackaday feed capture for creative engineering/physical-computing records, evaluated for build details, author/source links and repeat coverage before adding any scoring changes. After that, inspect a first-party GitHub discovery path that requires a durable project README or release artifact, and structured University of Prishtina/institutional announcements paired with a credible independent Kosovo news feed. Keep automated Balkan Insight ingestion deferred until its reuse/access terms are resolved; no local publisher article text or images should be copied based only on feed access.

Philosophy and essay discovery remains a separate gap: prefer a source with an explicit RSS/Atom endpoint and clear republication policy, then assess actual argument quality rather than accepting a philosophy label. Do not add a large source roster simply to increase article counts.

## Frozen evaluation

Review captures offline with their preserved history inputs. October10's actual run had empty history; additionally evaluate the recovered October9 prior state to distinguish continuity repair from editorial changes. September26 used an earlier profile/editorial policy and is a historical comparison, not a current-policy identical-input control.

Keep review outputs outside canonical publication directories. Never register them as delivered or modify shared history, snapshots, original editions, images or private reader feedback. Public tests use synthetic content; captured article text and images remain private.
