"""Words that tell nothing about a person, which a web request may always carry
(`assistant.agent.security.web_warning`): small words, the words people look things up
with, everyday things, days and months, and the words Splash's own lines are made of.

Names, places, companies, illnesses, trades, sums and the like are left out on purpose:
one of those, taken from the person's own things, does say something. The list needs no
care for completeness: a plain word that is missing costs one question too many.
"""

import re
import unicodedata

from assistant import clock

_TEXT = """
a about above across after again against ago ahead all almost alone along already also
although always am among an and another any anybody anyone anything anyway anywhere are
aren't around as at away back be because been before behind being below beside besides
between beyond both but by came can can't cannot come coming could couldn't did didn't
do does doesn't doing don't done down during each either else enough especially etc even
ever every everybody everyone everything everywhere except far few for from further get
gets getting give given giving go goes going gone got had hadn't has hasn't have haven't
having he he'd he'll he's hello her here hers herself hey hi him himself his how however
i i'd i'll i'm i've if in indeed inside instead into is isn't it it's its itself just
keep keeping kept later least less let let's lets likely little lot lots made make makes
making many may maybe me might mine more most mostly much must my myself near nearly
neither never next no nobody none nor not nothing now nowhere of off often oh ok okay on
once only onto or other others otherwise our ours ourselves out outside over own per
perhaps please probably put puts putting quite rather really said same say saying says
shall she she'd she'll she's should shouldn't since so some somebody someone something
sometimes somewhere soon still such take taken takes taking than thank thanks that
that's the their theirs them themselves then there there's therefore these they they'd
they'll they're they've this those though through throughout till to together too took
toward towards under unless until up upon us use used uses using usually very via was
wasn't we we'd we'll we're we've well went were weren't what what's whatever when
whenever where wherever whether which while who whole whom whose why will with within
without won't would wouldn't yes yet you you'd you'll you're you've your yours yourself

add added best better buy buying cheap cheaper cheapest closed closest closing compare
compared comparison cost costs count create current definition difference different
directions earlier easy edit example examples explain explained fast find finding found
free full good great guide guides help helpful high idea ideas important info
information instructions kind latest learn learning length like list local long look
looking looks low map maps match matching mean meaning means method methods nearby
nearest new newest news normal official old online open opening option options order
page pages popular possible price prices question questions quick quickly recent
recommended result results review reviews right rule rules safe sale search searched searching
sell short show showing similar simple site sites slow small source sources start
starting steps stop suggest suggested suggestion suggestions summary tip tips top
tutorial type types typical update updated usual version versus vs way ways web website
websites worst worth wrong

address afternoon age answer answers app appointment appointments apps area ask
asked asking baby bad bag bed
begin beginner beginners beginning big bigger biggest birthday birthdays bit black blue
book booking bookings books bottom
box brackets break breakfast bring brother brown button call called calls car card cards care carefully
case celebration celebrations center centre chance change changed changes changing
check child children choose
city claim class clean clear clock close clothes cloud coach coffee cold color colour common company
computer conference conferences connect cook cooking cool correct country cup curious cut dad daily
dark daughter day days deal
decide decision depend desk detail details difficult dinner door draw drink drive early
eat eating empty end ending enjoy evening event events exact exactly experience extra
eye face fact facts fall family father feel feeling file files fill film final finally
fine finish finished fire first fit fix floor follow food foot form forward friend
friends front fun future game games garden general gently gift glass goal goals green greet grey
ground group groups grow growing guess habit habits half hand hands happen happened happens
happy hard head health healthy hear heart heat heavy hold holiday home honestly hope hot hour
hours house huge husband image inch interested interesting interview item items job jobs
join key kid kids kitchen know known language large last late lately lead leave left letter
level life light line lines link links listen live living longer lose love lunch machine
main man manage manager mark matter meal meals meet meeting meetings member mention met
microphone middle mind
minute minutes miss missing mom moment money month monthly months morning mornings
mother move moved movie moving mum music name names need needed needs nice night nights noon notepad
number numbers office older one ones oven pad paper parent parents park part parts party
pass past pay paying people perfect person personal phone photo photos pick picture pictures
piece pieces place places plain plan planned planning plans plant plants play playing
point points practice prepare present pretty problem problems program project projects
public pull purple push quality quiet rain reach read reading ready real reason reasons
recipe recipes red relax remember repair reservation reservations rest
restaurant return rice ride ring road room
rooms routine run running schedule school sea season seat second seconds see seeing seem
seen send sentence service session sessions set setting settings settled several shape share shoe shoes
shop shopping side
sign simply sister sit size skill skills sleep sleeping smile snow son song sort sound space
speak special spend spring stand station stay stayed step store stories story straight street
strong student study studying stuff style summer sun sure swim system table talk talking
tea teach team tell telling term test text thing things think thinking thought tidy tie time timer times
tiny title today told tomorrow tonight tool total touch town track train training travel tree
trees trip true try trying turn understand useful user view visit voice wait waiting
wake walk walking walks wall want wanted wants warm warmly wash watch watching water weather
week weekday weekdays weekend weekends weekly weeks white wide wife window winter wish
woman wonder wood word words work worked working workout works world worry write writing
written yard year yearly years yellow yesterday young

monday mondays tuesday tuesdays wednesday wednesdays thursday thursdays friday fridays
saturday saturdays sunday sundays january february march april june july august
september october november december unknown available

two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty
fifty hundred thousand million twice third fourth fifth percent dollar dollars euro
euros pound pounds

archive archived attachment bcc body browser calendar calendars cancel cancelled chat
chats connected conversation conversations copy date dates delete deleted description
document documents downloaded draft drafts due email emails error failed forget
forgotten gmail inbox invitation invitations invited knowledge label labels location mac
mail mails marked memories memory message messages mode named note notes notification
notifications opened organizer overdue participant participants passage passages pinned
private promise received refer remark reminder reminders remove removed replies reply
request row rows save saved screen select selected sender sent shown splash spoken
starred started status subject tab tag talked thread today's typed undated undo unread
unstarred untitled

com htm html http https index net org php wiki wikipedia www
"""

_WORD = re.compile(r"[^\W_]+(?:['’‘][^\W_]+)*")


def _form(word: str) -> str:
    """The form two words are compared in: one for a word, its possessive and its plural
    in s, whatever its case, its accents and its apostrophes."""
    word = unicodedata.normalize("NFKD", word).casefold()
    word = "".join(c for c in word if not unicodedata.combining(c))
    word = re.sub(r"['’‘]s$", "", word)
    word = re.sub(r"['’‘]", "", word)
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    return word


_PLAIN = frozenset(_form(word) for word in _TEXT.split())


def telling(text: str) -> dict[str, str]:
    """The words of `text` that could tell something about a person, as they stand
    there, each by the form it is compared in: a word that is not a plain one, and of
    three characters or more (the day of a month, an hour and an age are too common to
    tell anything). This year, the last and the next are plain."""
    year = int(clock.today()[:4])
    plain = _PLAIN | {str(year - 1), str(year), str(year + 1)}
    found: dict[str, str] = {}
    for word in _WORD.findall(unicodedata.normalize("NFKC", text)):
        form = _form(word)
        if len(form) > 2 and form not in plain:
            found.setdefault(form, word)
    return found
