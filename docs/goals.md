# Locks, quests and mails

What the game asks of its players and gives them is the owner's to choose: which songs, charts and items are locked and
what opens them, the quests of the QUEST screen, and the mails of MESSAGE. A server whose owner touches none of it has
every song open, no quest and no mail.

## Locks

A lock is on a song, a chart or an item. It says what opens it: one condition or up to five, any one of them or all
together.

| Condition | Opens it for a player |
|:---|:---|
| Level | from that level |
| MAX POINT, Q POINT | who pays the price, once, in the game's own window (songs alone) |
| Quest | who has done that quest |
| Record | whose best play is a clear, a rank, an all combo, a perfect play, a score or an accuracy: on one song, or on so many songs of a LINE, a difficulty or so many stars |
| Achievement | who has it |
| Plays | after so many plays, of any song or of one |
| Date | from that day and hour |
| Gift | who has it from a quest, a mail or the owner's hand |
| Nobody | no one: it stays locked |

- **A song** that is locked stays in the list with a padlock and a word or two on its jacket; a tap says the whole
  condition and how far the player is with it. A song whose condition is a price opens as it is paid there, for what the
  window asks: with another price by then nothing is taken, and the window has the new one the next time.
- **A chart** that is locked says so in the place of its price, and START opens the same window.
- **An item** that is locked is not among the player's, is not worn and is not for sale to them.
- **Who has played it keeps it**, unless the lock says otherwise. An item a player bought or was given stays theirs under a
  later lock.
- **One player** can have something unlocked, locked or left to its lock by hand, whether it has a lock or none. That goes before
  every lock, and before what they paid for or were given: left to its lock again, that counts as it did.
- **As a condition comes to hold**, the player's game shows a line over the song list with the names.
- A play of something locked is not kept.

With several conditions any one of them is enough, or all are needed. What a player was given is open to them whatever the
others say, so a gift cannot be one of several that are all needed; and the game asks for one price, so those have one at most.

A lock may begin and end at a time. The same lock goes on many songs at once. A condition only a play of what it locks could
meet is refused: a song that opens as it is cleared itself, or one that asks for every song of the server. So is a lock with
which something could never be opened any more, and the refusal names it: two songs that ask for each other, a quest that asks for
the song it opens, a song locked for everybody that another one asks for. What counts is a player who begins anew, with what is
open to them, what they can buy, the quests that can be done and the mails there are.

A condition a lock has already stays when the lock is changed, also when its quest or its song is gone by then. A lock whose
conditions nobody can meet any more says so in the list: its quest is off, over or deleted, or it waits for a gift that no quest
and no mail gives. Before a quest is deleted or a place turned off, the pages name what nothing else opens and can unlock it in
the same step.

For how many players a lock is open is one number: who meets it, with those who keep what they played. Of several things locked
together it is the players who have all of them. On a server with very many plays it comes a moment after the page it stands on.

What **a play of a chart** costs is the game's own (a few charts cost some MAX POINT) until the owner sets another price, or
none. A game that is on has the new price after its next play, and pays what it shows until then.

## Quests

The QUEST screen has three places. Each has a line of quests and a rule for when the next one comes: each day, each week
from a day and an hour, or as the one before is done. In each place a player has one quest at a time.

A quest has one to five goals (clears, ranks, all combos, perfect plays, scores, accuracies, combos or just plays, on any
song, one song, a LINE, a difficulty or so many stars, so many times, each song once or not) and up to three gifts: MAX
POINT, Q POINT, EXP, a song or an item; the command line and the API can give a chart too. It counts from the moment a player
has it, and the gifts are theirs as the last goal is reached: the result screen says so. The quest's own page in the game shows
all its goals; a text that has no room beside them is left out there.

A quest can be changed while players are at it. A goal that asks the same of a play goes on from its count, wherever it stands
in the list and whatever its new number: with all its goals reached a quest is done with the player's next play. A goal that
asks for something else begins at 0. Once a quest is deleted, whoever had done it keeps what it gave and what its lock opened;
the others read that it can no longer be opened that way. No quest ever gets the number of one before it.

Four lines are ready-made: a weekly one of twelve quests, a daily one, a row of steps for new players, and the licences from
level to level. The licences start above the level new players start at. A line that is turned off and on again is as it was: the
owner's changes to its quests, those that were off or deleted, and when the next one comes. The day and the hour are the place's,
whichever line is on.

A quest that this server's songs cannot finish, or whose song no player who begins anew could ever open, stands aside, and the next
one is there. One that asks for a song only the quest itself opens is refused.

## Mails

A mail goes to everybody, to players who come from now on, or to some by name, at once or at a time to come. It has a line for
the list, a text, and one gift or none, and waits for a number of days or until it is taken back. Without a text the game's window
says its line and its gift. A player has the gift as they open the mail, once, in the game's MESSAGE or on their MY PAGE of the
site. A welcome mail for new players is ready-made.

It can have a picture as well, which the mailbox on the site shows: the game's own window has text alone.

Until its time a mail can be changed, whole or in part, or not sent at all. Once it is out it is not changed any more, but can be
taken back from whoever has not opened it; what was opened stays with whoever opened it. Taken back or not sent, a mail stays in
the list with its picture and who opened it, until it is removed from there.

## On the admin pages

<img src="images/admin-game.jpg" width="900" alt="The Game page of the admin pages: the three places of the QUEST screen with the quest that is on in each, its gift, how many did it and when the next one comes; the mails with how many opened them and the welcome mail; what is locked, a jacket for each condition with the game's word on it and for how many it is open">

- **Game** has the three places of the QUEST screen, the mails and what is locked, by what opens it. A place's switch turns it off, and on
  again with the quests it had on.
- **A place** opens as its line: the quest that is on as the game shows it, who did it and how far the others are, and the quests
  after it with their days. Two keys at each of them, or the mouse, move it earlier or later; the one that is on stays.
- **A quest** takes up to four steps: its goals, its rewards, its words, whose it is and when. It can be saved at each of them: it then
  has a name from its goals, the place's usual reward, and comes after the quest that is on.
- **A mail** takes three: its words and its picture, its gift, whom it is for and how long. One with a time to come can be changed in the
  same form until it goes out. One that was taken back, or not sent, stays in the list until it is deleted there.
- **What is locked** stands in groups, by what opens it. A lock that nothing opens any more is marked on its group, on its song and on a
  player's page; a press leads to it.

<img src="images/admin-quest.jpg" width="900" alt="A quest being made: its four steps at the top, at the left the game's QUEST screen with the quest as it is so far, at the right what finishes it, how many, in which LINE, difficulty and stars">

- **Songs** says at each song what opens it and for how many players it is open. Songs are ticked one by one, or all that a search, a genre
  or the key **Locked** leaves; then **Lock** asks what opens them, **Charts** takes their charts by LINE, difficulty and stars, with what a
  play of them costs, and **Unlock** takes their locks away. The sheet has the jacket and the window as the game will show them, and for how
  many players it would be open now. The list says how many of a song's charts are locked and how many have a price.

<img src="images/admin-lock.jpg" width="900" alt="Two songs being locked on the Songs page: the jacket with LV.20 on it and the game's window saying Opens at level 20, that 13 of 16 players could still open them, then the ten conditions with Level chosen, the level, and that they stay unlocked for players with a record on them">

- **A player's page** has what is locked for them and how far they are with it, each with the button that unlocks it for them alone; their
  quests, goal by goal; their mails, and one to them alone.

A sheet with something written in it asks once before it closes. Unlocking a group, taking a mail back, deleting a quest and turning a
place off ask first; where a quest alone opens something, the question names it and can unlock it in the same step. After an unlock
**Undo** locks the same things again as they were, until the page is left.

Who saves a lock, a quest or a mail that another admin changed or deleted in the meantime is told so, and nothing is changed.

## On the players' site

<img src="images/site-songs.jpg" width="900" alt="The song list of the site: locked songs with a dark jacket, what opens each on it and how far the player is along its foot; three keys for all, the open and the locked ones">

- **SONGS** has the locked songs with a dark jacket and the game's word on it, and how far the player is along its foot.
  Three keys show all of them, the open ones or the locked ones.
- **A song's page** says what opens the song and each of its charts, with the player's own figures, and what a play of a chart costs.
- **MY PAGE, Quests**: the quests of the QUEST screen with every goal, what they give and until when, and the finished ones.
- **MY PAGE, Mail**: every mail of the player's, opened or not, with its picture and its links, and the gift taken there. The number
  of unopened ones is at the player's badge in the menu. One whose days ended before it was opened stays there for 90 days, to read: its
  gift cannot be taken any more.
- **MY PAGE, Profile**: the items that have a lock, those still locked with what opens them.

<img src="images/site-quests.jpg" width="900" alt="MY PAGE's quests: a weekly one, a daily one and the next licence, each with its goals, how far each is and its gifts">

<img src="images/site-mail.jpg" width="900" alt="MY PAGE's mailbox: the mails at the left, the one that is read beside them with its picture and its links">

An account that is linked to no game player reads what opens a song and has neither quests nor mails. A part the server does not
use is not on the site at all.

## Both languages

Every sentence the server makes is in Korean and in English, and a player's game shows its own language's. An owner's own
words can be written in both, or in one of them, which then stands in both.

## Older apps

The apps and the PC client of 0.14.0 show all of it. One of before has the songs, charts and items locked as well, without the
words on them, and no quests and mails; at its start it says that there is a new app. A LINE in which a chart has a price or
a lock shows three charts there, without EASY; the new ones show all four.

## On the command line

`./opendmtq game` (on Windows `OpenDMTQ.exe game`) does all of it on the server PC, with the server running or not:

```sh
./opendmtq game                                     # what is locked, each place's quest, the mails
./opendmtq game songs planes                        # songs by their titles or number, with their charts' (without words: every song)

./opendmtq game lock "Paper Planes" --level 20
./opendmtq game lock song:12,15 --record grade=A,line=4,count=10 --max 5000 --look
./opendmtq game lock chart:120 --record grade=A,count=10 --plays 200 --every
./opendmtq game lock songs --nobody                 # every song locked
./opendmtq game locks
./opendmtq game unlock song:12                      # --all: everything
./opendmtq game open 7 song:12                      # for player 7 alone: open, close, rule
./opendmtq game price chart:120 500                 # own: what the game's own table has

./opendmtq game quest on weekly                     # daily, steps, licences; a quest's number
./opendmtq game quest add --place game --goal clear,count=3,different --goal all-combo --gift max=2000 --name "Warm up"
./opendmtq game quest place weekly --day friday --hour 20
./opendmtq game quest place weekly --off            # --on: with the quests it had on
./opendmtq game quests

./opendmtq game mail send "Thanks for playing" --text "See you on Friday." --gift q=50 --days 14
./opendmtq game mail send "The winter cup" --text "Saturday at 8." --picture cup.png
./opendmtq game mail send "Happy new year" --gift q=2027 --from "2027-01-01 00:00"
./opendmtq game mail change 4 --gift q=99 --picture fireworks.jpg    # until its time comes; what is not named stays
./opendmtq game mail back 3                         # from those who have not opened it; one with a time to come is not sent
./opendmtq game mail remove 3                       # and off the list
./opendmtq game mail on welcome
./opendmtq game mails

./opendmtq game player 7                            # what is locked for them, their quests, their mails
```

`--look` says what a lock would be and for how many players it would be open, and keeps nothing. `./opendmtq game lock --help`
has every condition.

## By a program

The API has the same under [Locks](api.md#locks), [Quests](api.md#quests) and [Mails](api.md#mails). Each lock, quest and mail has a
`version` there; a change that sends it as `if_version` is refused (409 `changed_meanwhile`) once it is another one. Discord and Slack
can hear of a quest done and of a locked song that opened for a player.

## Backups, moves and deleting

- **A season started over** is one step: **Start a new season** on the **Server** page, or
  `./opendmtq delete-data database`. The players go, with what they did, opened and were sent. Every lock, quest and price
  stays, and so do the start values, the mails for new players, the welcome among them, and the planned mails to everybody.
  A quest of a day or a week and a lock's times go on by the calendar; a row of steps begins again with each player.
- **A backup** has the locks, the quests, the mails, and who did, opened and has what.
- **A move** to another database, or of the whole data folder, takes everything along.
- **A reset of a player's game state** takes their quests, their mails and what they opened back to the beginning: a mail that
  waits for everybody waits for them again. **Deleting a player** takes it all away.
