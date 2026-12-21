#!/usr/bin/env python
'''Command patterns for the RotorHazard voice assistant.

One declaration per command serves two purposes: it produces the vocabulary the
Vosk grammar is built from, and it matches recognized text back to a command.
Keeping those from one source matters, because a grammar restricts what can be
recognized at all -- a phrasing the matcher knows but the grammar does not
contain can never be heard, and the mismatch is invisible until someone says it.

Pattern syntax:
    word            required, must appear in order
    [word ...]      optional, may be absent
    (this|that)     alternatives, one required
    <pilot>         slot, filled from a caller-supplied value list

Matching is an ordered subsequence rather than an exact sequence, so filler
words, a dropped word, or Vosk's [unk] token between the words that matter do
not break a command. That looseness is safe here only because the grammar has
already restricted the vocabulary to these words.
'''

import os
import re

SLOT_RE = re.compile(r'^<(\w+)>$')

# What the small words of a command get heard as: "last lap for David" as "last
# lap four david", "by David" as "five david", and "missed the last lap" as
# "missed a last lap". One of these is skipped in that place in a contiguous
# command that allows it, before a slot and before any other word.
MISHEARD_BEFORE_SLOT = ('four', 'five')
MISHEARD_BEFORE_WORD = ('a',)


class Token():
    '''One element of a pattern: a literal, an alternation, or a slot.'''

    def __init__(self, text, optional=False):
        self.optional = optional
        self.slot = None
        self.words = []
        match = SLOT_RE.match(text)
        if match:
            self.slot = match.group(1)
        elif text.startswith('(') and text.endswith(')'):
            self.words = text[1:-1].split('|')
        else:
            self.words = [text]

    def literals(self):
        '''Words this token contributes to the grammar vocabulary.'''
        out = []
        for word in self.words:
            out.extend(word.split())
        return out

    def matches(self, words, pos, slot_values):
        '''Return the number of words consumed at pos, or 0 for no match.

        The longest candidate wins. Taking the first one that fits makes any
        value that begins another value shadow it forever: with pilots "Steven"
        and "Steven G" in a slot, "steven g" matched "steven" because it was
        tried first, so the pilot with the distinguishing name could never be
        picked. That defeats the whole point of a longer name.
        '''
        candidates = slot_values.get(self.slot, []) if self.slot else self.words
        best = 0
        for value in candidates:
            parts = value.split()
            if len(parts) > best and words[pos:pos + len(parts)] == parts:
                best = len(parts)
        return best


def parse_pattern(text):
    '''Split a pattern string into Tokens, honouring [optional] groups.'''
    tokens = []
    for chunk in re.findall(r'\[[^\]]*\]|\([^)]*\)|<\w+>|\S+', text):
        if chunk.startswith('['):
            for word in chunk[1:-1].split():
                tokens.append(Token(word, optional=True))
        else:
            tokens.append(Token(chunk))
    return tokens


class Command():
    '''A named command, its phrasings, and what to run when it matches.'''

    def __init__(self, name, patterns, handler=None, contiguous=False, misheard=False):
        self.name = name
        self.patterns = [parse_pattern(p) for p in patterns]
        self.raw_patterns = list(patterns)
        self.handler = handler
        self.contiguous = contiguous
        self.misheard = misheard

    def vocabulary(self):
        out = []
        for tokens in self.patterns:
            for token in tokens:
                out.extend(token.literals())
        return out

    def match(self, words, slot_values):
        '''Best (score, slots) over this command's patterns, or (0, None).'''
        score, slots, _ = self.match_at(words, slot_values)
        return score, slots

    def match_at(self, words, slot_values):
        '''Best (score, slots, first) over this command's patterns, first being
        where its first matched word is; (0, None, None) for no match. Of equal
        scores the earliest start is kept.'''
        best = (0, None, None)
        for tokens in self.patterns:
            score, slots, _, first = self._walk(tokens, words, slot_values)
            if score > best[0] or (score and score == best[0] and first < best[2]):
                best = (score, slots, first)
        return best

    def extends(self, words, slot_values, at_least):
        '''Whether a phrasing begins with all of words, scoring at_least on them,
        and still has a required token to come.'''
        for tokens in self.patterns:
            for cut in range(1, len(tokens)):
                if all(token.optional for token in tokens[cut:]):
                    break
                score, _, end, _ = self._walk(tokens[:cut], words, slot_values)
                if score and score >= at_least and end == len(words):
                    return True
        return False

    def _match_pattern(self, tokens, words, slot_values):
        '''(score, slots) for one phrasing; see _walk.'''
        score, slots, _, _ = self._walk(tokens, words, slot_values)
        return score, slots

    def _walk(self, tokens, words, slot_values):
        """Ordered-subsequence match, returning (score, slots, end, first). Score
        counts words matched, 0 if a required token is missing; end is the
        position after the last word matched, first that of the first.

        A contiguous command gives that up after its first token: the rest must
        follow immediately. "Stop race" has to mean stop the race and nothing
        else, and subsequence matching would let it mean the "stop" and the
        "race" in any sentence containing both.

        The words being matched have already had [unk] removed, so "the" and
        every other word outside the grammar is invisible here and "stop the
        race" is contiguous. What contiguity rules out is another word of the
        grammar coming between -- "stop ... race format", say -- not ordinary
        speech between the words that matter.
        """
        pos = 0
        score = 0
        slots = {}
        started = False
        first = None
        for index, token in enumerate(tokens):
            found = 0
            probe = pos
            # skip over unrelated words to allow filler between the words that
            # matter, unless this command has said its words must stay together
            together = self.contiguous and started
            limit = pos + 1 if together else len(words)
            if together and self.misheard and pos < len(words) and words[pos] in (
                    MISHEARD_BEFORE_SLOT if token.slot else MISHEARD_BEFORE_WORD):
                limit += 1
            while probe < len(words) and probe < limit:
                used = token.matches(words, probe, slot_values)
                if used:
                    found = used
                    break
                probe += 1
            if found and token.slot and not together:
                # A slot takes the value nearest the word that follows it, not
                # the first one heard. "What was David's fastest lap" decoded as
                # "what wags david fastest lap" -- "was" became a pilot in the
                # heat -- and the first name found answered for the wrong pilot.
                # The name beside "fastest" is the one that was meant.
                probe, found = self._nearest_slot(tokens, index, words, probe, found,
                                                  slot_values)
            if found:
                if token.slot:
                    slots[token.slot] = ' '.join(words[probe:probe + found])
                pos = probe + found
                score += found
                if first is None:
                    first = probe
                started = True
            elif not token.optional:
                return 0, None, 0, None
        return score, slots, pos, first

    @staticmethod
    def _nearest_slot(tokens, index, words, probe, found, slot_values):
        '''Move a slot match to the last value before the next required literal.

        Only a literal that follows can anchor it; a slot at the end of the
        pattern keeps the first value found, since nothing after it says
        which was meant.
        '''
        anchor = next((t for t in tokens[index + 1:] if not t.optional), None)
        if anchor is None or anchor.slot:
            return probe, found
        scan = probe + found
        while scan < len(words):
            if anchor.matches(words, scan, slot_values):
                break
            used = tokens[index].matches(words, scan, slot_values)
            if used:
                probe, found = scan, used
            scan += 1
        return probe, found


class CommandSet():
    '''All commands, with grammar generation and best-match dispatch.'''

    def __init__(self, commands, slot_values=None):
        self.commands = list(commands)
        self.slot_values = slot_values or {}
        # words in the grammar that mean nothing to any command, dropped before
        # matching exactly as the unknown token is; see set_fillers
        self.fillers = set()

    def set_fillers(self, words):
        '''Name the grammar words that are filler and nothing else.

        A word can be put in the grammar only so the decoder has somewhere to
        land a sound that would otherwise be forced onto a word that matters --
        "for" beside the number "four". Such a word has to vanish here the way
        an unknown word does, or it breaks the commands whose words must stay
        together: "stop the race" decoded as "stop to race", and the "to" that
        had been invisible as [unk] now stood between "stop" and "race".
        '''
        self.fillers = set(w.lower() for w in words)

    def set_slot(self, name, values):
        '''Replace a slot's values, e.g. the callsigns in the current heat.'''
        self.slot_values[name] = [v.lower() for v in values]

    def vocabulary(self, extra=()):
        """Every entry the grammar must contain for these commands to be heard.

        A Vosk grammar is a list of phrases, not words, so a slot value of more
        than one word goes in whole rather than split. Splitting it puts each
        part in the grammar as a word the decoder may emit on its own: a pilot
        whose spoken form is "e t" put a bare "e" in the vocabulary, and an
        outdoor session decoded it out of noise 33 times, wedged into wake
        phrases as "e rotor hazard" and "who e hazard". Kept whole, the decoder
        can produce "e t" and has no way to produce either letter alone.

        Matching already worked this way -- a slot value is compared against
        consecutive words -- so a fragment of a name never matched anything. It
        only gave noise something to land on.
        """
        entries = set(extra)
        for command in self.commands:
            entries.update(command.vocabulary())
        for values in self.slot_values.values():
            entries.update(values)
        return sorted(e for e in entries if e)

    def _words(self, text):
        '''The words that matter: [unk] and fillers removed.'''
        return [w for w in text.lower().split() if w != '[unk]' and w not in self.fillers]

    def could_extend(self, text):
        '''Whether more words could make text a match at least as good as its best.

        "what was the fastest speed today" is a whole command, and so is the
        same followed by "for david"; something that is complete now may only
        be part of what is being said.
        '''
        words = self._words(text)
        if not words:
            return False
        best = max(command.match(words, self.slot_values)[0] for command in self.commands)
        return any(command.extends(words, self.slot_values, best) for command in self.commands)

    def match(self, text, margin=1):
        '''Return (command, slots) for the best match, or (None, reason).

        A tie between different commands goes to the one whose words start
        first, since a command is said straight after the wake phrase and what
        trails it is usually noise or the timer: "start to race status" is
        start race. A tie that starts in the same place too is refused rather
        than guessed: acting on the wrong one is worse than asking again.
        '''
        words = self._words(text)
        if not words:
            return None, 'empty'
        scored = []
        for command in self.commands:
            score, slots, first = command.match_at(words, self.slot_values)
            if score:
                scored.append((score, first, command, slots))
        if not scored:
            return None, 'no match'
        scored.sort(key=lambda item: (-item[0], item[1]))
        if len(scored) > 1 and scored[0][0] - scored[1][0] < margin:
            tied = [item for item in scored if scored[0][0] - item[0] < margin]
            if tied[0][1] == tied[1][1]:
                return None, 'ambiguous between {} and {}'.format(
                    tied[0][2].name, tied[1][2].name)
        return scored[0][2], scored[0][3]


def load_definitions(path):
    '''Read a command-definitions file into {name: [pattern, ...]}.

    Format is deliberately plain so phrasings can be added without touching code:
    a {name} line starts a command, and every non-blank, non-comment line after
    it is one phrasing. Handlers stay in Python and are matched up by name.

    Braces rather than brackets, because brackets already mean "optional" inside
    a pattern -- a phrasing that happened to be entirely optional would otherwise
    be read as a section header.
    '''
    definitions = {}
    name = None
    with open(path, encoding='utf-8') as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.split('#', 1)[0].strip()
            if not line:
                continue
            if line.startswith('{') and line.endswith('}'):
                name = line[1:-1].strip()
                if not name:
                    raise ValueError('{}:{}: empty command name'.format(path, lineno))
                definitions.setdefault(name, [])
            elif name is None:
                raise ValueError('{}:{}: pattern before any {{command}} line'.format(path, lineno))
            else:
                definitions[name].append(line)
    return definitions


def build_command_set(path, handlers, contiguous=(), skip=(), misheard=()):
    """Load definitions and pair them with handlers, returning (CommandSet, warnings).

    A name in the file with no handler, or a handler with no patterns, is
    reported rather than silently ignored -- either one means a command that
    cannot work, and both are easy to introduce by a rename.

    skip names commands to leave out entirely, and leaves out their words with
    them. That is the point of dropping them here rather than refusing them when
    they match: a phrasing that is never going to be acted on should not be in
    the grammar at all, because every word in the grammar is one more thing
    noise can be decoded as.

    misheard names the contiguous commands that skip a small word heard as
    something else; see MISHEARD_BEFORE_SLOT.
    """
    definitions = load_definitions(path)
    warnings = []
    commands = []
    for name, patterns in definitions.items():
        if name in skip:
            continue
        if not patterns:
            warnings.append('command {{{}}} has no phrasings'.format(name))
            continue
        if name not in handlers:
            warnings.append('command {{{}}} has no handler in the program'.format(name))
            continue
        commands.append(Command(name, patterns, handler=handlers[name],
                                contiguous=name in contiguous,
                                misheard=name in misheard))
    for name in handlers:
        if name not in definitions:
            warnings.append('handler {!r} has no {{{}}} section in {}'.format(
                name, name, os.path.basename(path)))
    return CommandSet(commands), warnings


def example_phrase(pattern, slot_examples=None):
    '''Render a pattern into one speakable example, for menus and help text.

    Optional groups are kept (they read more naturally than the bare minimum),
    the first alternative is chosen, and slots take a sample value.
    '''
    slot_examples = slot_examples or {}
    words = []
    for chunk in re.findall(r'\[[^\]]*\]|\([^)]*\)|<\w+>|\S+', pattern):
        if chunk.startswith('['):
            words.append(chunk[1:-1].strip())
        elif chunk.startswith('('):
            words.append(chunk[1:-1].split('|')[0])
        elif chunk.startswith('<'):
            words.append(slot_examples.get(chunk[1:-1], chunk[1:-1]))
        else:
            words.append(chunk)
    return ' '.join(w for w in words if w)
