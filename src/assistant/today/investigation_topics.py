"""Reviewed public vocabulary. Only data in this catalog can leave the demo."""

from .public_study import Topic

TOPICS = {
    "photos": Topic(
        "Protect a personal digital photo collection against loss with independent backup copies",
        (
            "personal digital archiving digital photos copies store different locations photographs",
            "digital preservation personal files backup copies locations personal archiving university libraries",
        ),
        "copies backups locations different places store media multiple copy",
        {
            "archives.newschool.edu": "The New School Archives",
            "digitalpreservation.gov": "Library of Congress",
            "loc.gov": "Library of Congress",
            "dos.fl.gov": "Florida Department of State",
            "libguides.colorado.edu": "University of Colorado Boulder",
            "guides.lib.purdue.edu": "Purdue University Libraries",
            "archives.gov": "National Archives",
            "cambridgeincolour.com": "Cambridge in Colour",
            "guides.augusta.edu": "Augusta University",
        },
        (
            "https://archives.newschool.edu/programs-and-services/personal-digital-archiving",
            "https://dos.fl.gov/library-archives/archives/preserve/specifics/digital/",
            "https://www.cambridgeincolour.com/tutorials/archival-photo-backup.htm",
            "https://digitalpreservation.gov/personalarchiving/photos.html",
        ),
        "copies backup copy backups",
    ),
    "guitar": Topic(
        "Smoother chord changes on guitar with a practice exercise",
        (
            "guitar practice chord changes switch between two chords slowly metronome beginner guitar lessons",
            "practice metronome shift between chords two chords slowly acoustic guitar change exercise",
        ),
        "guitar change chord switch practice smoothly transitions beat tempo metronome shift fingers",
        {
            "acousticguitar.com": "Acoustic Guitar",
            "playingbetterguitar.com": "Playing Better Guitar",
            "fretster.app": "Fretster",
            "justinguitar.com": "JustinGuitar",
            "fender.com": "Fender",
            "chopsforge.com": "ChopsForge",
            "guitarworld.com": "Guitar World",
        },
        (
            "https://acousticguitar.com/practice-with-a-metronome-to-shift-between-chords/",
            "https://playingbetterguitar.com/chord-transition-practice/",
            "https://fretster.app/exercises/chord-changes",
        ),
        "chord chords switching switch",
    ),
    "drawing": Topic(
        "Make flat drawings show depth and distance",
        (
            "drawing show depth overlapping objects distance relative size art lesson",
            "art perspective drawing near far objects teaching depth size overlap museum",
        ),
        "depth drawing near far size objects overlapping distance smaller larger shapes front",
        {
            "crayola.com": "Crayola",
            "perspectiveresearchcentre.com": "Perspective Research Centre",
            "getty.edu": "Getty",
            "smarthistory.org": "Smarthistory",
            "nga.gov": "National Gallery of Art",
            "tate.org.uk": "Tate",
            "pressbooks.palomar.edu": "Palomar College",
            "courses.byui.edu": "BYU–Idaho Department of Art",
            "psych.hanover.edu": "Hanover College",
        },
        (
            "https://courses.byui.edu/art110_new/art110/week09/overlapping.html",
            "https://www.getty.edu/education/teachers/classroom_resources/curricula/landscapes/lesson02.html",
            "https://pressbooks.palomar.edu/art102/chapter/perspective/",
            "https://psych.hanover.edu/krantz/art/inter.html",
        ),
        "overlap overlapping smaller larger size",
    ),
    "audio": Topic(
        "Smooth abrupt cuts between audio clips with fades",
        (
            "smooth audio transitions between clips crossfade audio editing fade in fade out",
            "audio editing crossfade clips prevent clicks transition sound Audacity Adobe Apple",
        ),
        "audio clips clicks fade crossfade transition abrupt smooth overlap editing volume",
        {
            "audacityteam.org": "Audacity",
            "manual.audacityteam.org": "Audacity",
            "support.apple.com": "Apple",
            "helpx.adobe.com": "Adobe",
            "adobe.com": "Adobe",
            "descript.com": "Descript",
            "izotope.com": "iZotope",
            "steinberg.help": "Steinberg",
        },
        (
            "https://www.audacityteam.org/manual/effects/fading/crossfade-clips/",
            "https://helpx.adobe.com/premiere/desktop/add-audio-effects/apply-audio-transitions/crossfade-between-audio-clips.html",
            "https://www.descript.com/blog/article/crossfade-audio-what-crossfade-is-and-how-to-edit-it",
        ),
        "fade crossfade fades fading crossfades",
    ),
}
