import type { UltraSkill } from '../ultra/routine';
import type { Proposition } from './notationPistes';

/** A flight with less than this many somersaults has none. */
const SOMERSAULT = 0.75;
/** Half twists the decoder is less sure of than this are left to the rules in a jump without somersault. */
const SURE = 0.5;

/**
 * What a jump is called when the rules and the routine decoder both read it, best first (issue #54). The rules count the somersaults; the
 * decoder, which holds all the flights together, knows better which way they go and how many half twists they hold, and what shape a plain
 * jump has. Where the two do not agree that there is a somersault, or the decoder has nothing, the rules stay.
 */
export function namedByBoth(rules: Proposition, flight: UltraSkill | null): Proposition[] {
  if (!flight || rules.somersaults == null) return [rules];
  const { movement, parts, hip } = flight;
  const turns = rules.somersaults >= SOMERSAULT;
  if (turns !== movement.somersaults >= SOMERSAULT) return [rules];
  const { elementId: _, ...read } = rules;
  const halfTwists = Math.round(2 * movement.twists);
  const both: Proposition = turns
    ? { ...read, direction: movement.direction, halfTwists }
    : {
        ...read,
        // Never read in the air: the decoder says straight without having seen it.
        position: Number.isFinite(hip) ? movement.position : rules.position,
        halfTwists: parts.twists >= SURE ? halfTwists : rules.halfTwists,
      };
  const same = (['direction', 'halfTwists', 'position'] as const).every((k) => both[k] === rules[k]);
  return same ? [rules] : [both, rules];
}
