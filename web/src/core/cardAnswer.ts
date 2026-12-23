import { normalized } from './handsfree'
import type { Decision } from './types'

/**
 * What words are to the question card that waits: its yes; its no; a moment's thought ("um",
 * "hold on"), which changes nothing; not surely an answer, so that it is asked again; or a
 * message, such as what to change.
 */
export type CardAnswer = 'yes' | 'no' | 'wait' | 'unsure' | 'message'

/** `no`: what its button for a no says, where that is more than "No". */
type Question = Pick<Decision, 'action' | 'title'> & { no?: string }

// The phrases of each kind, as `normalized` writes them ("don't" is "don t").
const HESITATION = ['u+m+', 'u+h+', 'h+m+', 'm+', 'e+r+m*', 'a+h+', 'o+h+', 'huh', 'well', 'so', 'hey', 'splash']
const AROUND = ['thanks', 'thank you', 'then', 'now']
const WAIT = [
  'wait', 'hold on', 'hang on', 'stop', 'pause', 'let me (?:think|see|check|look)',
  '(?:just |give me )?(?:a|one) (?:second|sec|minute|moment)',
]
// A yes to a person, but also what many a noise is heard as, and "wait".
const HUM = ['m+ ?hm+', 'uh huh', 'right']
// Words a cough, a sneeze or a laugh is heard as, too.
const SOFT_YES = ['yeah', 'ok', 'okay', 'all right', 'alright', 'good', 'great', 'perfect', 'fine', 'cool']
const YES = [
  ...SOFT_YES, 'yes', 'yep', 'yup', 'sure', 'sure thing', 'i ?m sure', 'of course', 'absolutely', 'definitely',
  'certainly', 'correct', 'exactly', 'please', 'please do', 'go ahead', 'go for it', 'why not', 'do (?:it|that|so)',
  '(?:sounds|looks) (?:good|right|great|fine)', 'that works', 'works for me',
  'that ?s (?:right|correct|good|great|perfect|fine|it)', 'confirm(?:ed)?', 'approved?',
  '(?:add|save|set|book|put) (?:it|that|this|them)(?: in| up| down)?',
]
const NO = [
  'no', 'nope', 'nah', 'no way', 'no need', 'not now', 'not today', 'never ?mind', 'please',
  '(?:don ?t|do not)(?: bother| (?:do|add|save|set|book|put|change|make|delete) (?:it|that|this|them))?',
  '(?:leave|skip|drop|cancel|forget) (?:it|that|this|them)', 'forget about it', 'cancel',
]

/** An answer is no longer than this. */
const MOST_WORDS = 12
/** A message this short that was not clearly heard is more likely a noise. */
const FEW_WORDS = 3

const THEM = '(?:it|that|this|them|these|those)'
const SMALL = '(?:the|this|that|these|a|an|my)'

/** The card's own words for its yes: its button's, its question's, and its verb with "it". */
function own({ action, title }: Question): string[] {
  const phrase = (words: string) =>
    normalized(words).split(' ').filter((word) => !new RegExp(`^${SMALL}$`).test(word)).join(` (?:${SMALL} )?`)
  const verb = normalized(action).split(' ')[0]
  return [phrase(action), phrase(title), verb && `${verb} ${THEM}`].filter(Boolean)
}

/** The card's own words for its no, where it has some: its button's, and its verb not done. */
function ownNo({ action, no }: Question): string[] {
  return no === undefined ? [] : [normalized(no), `(?:don ?t|do not) ${normalized(action).split(' ')[0]} ${THEM}`]
}

/** Whether `words`, an answer to `card`, say what they answer: "yes, keep them", and not "okay". */
export function saysWhat(card: Question, words: string): boolean {
  const phrases = [...own(card), ...ownNo(card)]
  return new RegExp(`(?:^| )(?:${phrases.join('|')})(?: |$)`, 'u').test(normalized(words))
}

/** Whether `said` is made of phrases of these kinds alone. */
const only = (said: string, ...kinds: string[][]) =>
  new RegExp(`^(?:(?:${kinds.flat().join('|')})(?: |$))+$`, 'u').test(said)

/**
 * What `words` are to `card`, by all of them: "Yes, but make it ten" is a message, and "Yes.
 * No, wait." is asked again. `clear`: they were typed, or were clearly heard as speech. When
 * they did not, a word that a noise is heard as is no yes, and a word or two no message.
 */
export function cardAnswer(card: Question, words: string, clear: boolean): CardAnswer {
  const said = normalized(words)
  if (!said) return 'wait'
  const count = said.split(' ').length
  if (count > MOST_WORDS) return 'message'
  const yes = [...YES, ...own(card)]
  const no = [...NO, ...ownNo(card)]
  if (only(said, HUM)) return 'unsure'
  if (only(said, HESITATION, WAIT)) return 'wait'
  if (only(said, HESITATION, AROUND)) return 'unsure'
  if (only(said, HESITATION, yes, AROUND)) return !clear && only(said, HESITATION, SOFT_YES) ? 'unsure' : 'yes'
  if (only(said, HESITATION, no, AROUND)) return 'no'
  if (only(said, HESITATION, HUM, WAIT, yes, no, AROUND)) return 'unsure'
  return !clear && count <= FEW_WORDS ? 'unsure' : 'message'
}
