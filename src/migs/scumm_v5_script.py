# SPDX-License-Identifier: GPL-3.0-or-later
"""SCUMM v5 script bytecode decoder (Monkey Island 2, Fate of Atlantis: DOS).

Walks a script instruction by instruction, reading every operand the way ScummVM's v5
interpreter does, so operands are never taken for opcodes. Source of truth:
ref/scummvm/engines/scumm/script_v5.cpp (`setupOpcodes` for the table, each `o5_*` handler for
its operands), with `ScummEngine::readVar` and `resStrLen` in script.cpp and
`getVerbEntrypoint` (script.cpp) for the `VERB` table. Only the branches that apply to v5 DOS
games without `GF_SMALL_HEADER` are followed (no FM-Towns, v3 or HE paths).

Operand encoding:
- A *var* operand is a uint16 LE; with bit 0x2000 set an index word follows (itself a var number
  when it has 0x2000, else a constant `& 0xFFF`) (`readVar`, `getResultPos`).
- `getVarOrDirectByte/Word(mask)`: a var when the current opcode byte has `mask` (PARAM_1 0x80,
  PARAM_2 0x40, PARAM_3 0x20), else a direct byte / int16. Handlers that read a sub-op byte
  (`_opcode = fetchScriptByte()`) take the bits from that byte for the operands after it.
- A word vararg (`getWordVararg`) is a run of (type byte, word-or-var) entries ended by 0xFF.
- An inline string runs to a 0 byte; 0xFF starts an escape: a code byte, then two more bytes
  unless the code is 1, 2, 3 or 8 (`resStrLen`).
- Conditionals end in a signed 16-bit relative jump offset.

The point of it here: `sound_calls` lists the sound-related instructions in each script, and
`script_blocks` yields every script in a game with the room it is stored in, so a song can be
titled by the room that starts it.

What `o5_soundKludge`'s argument list means (it is queued as-is to iMUSE's `doCommand`:
sound.cpp `Sound::soundKludge`, `processSoundQueues`; imuse/imuse.cpp `doCommand_internal`):
`a[0]` = `param << 8 | cmd`.
- `a[0] == -1`: process the queued sounds now (no iMUSE command).
- param 0: cmd 8 = start sound `a[1]`; 9 = stop sound `a[1]`; 10, 11 = stop all sounds;
  13 = sound status of `a[1]`; 6/7 = set/get master volume; 16-18 = volume channels.
- param 1 (0x100 + cmd): a command on the player of sound `a[1]` (2 volume, 3 pan, 4 transpose,
  6 speed, 7 jump, 9 set loop, 12/20 hook, 13 fade, ...), except 14 = enqueue a trigger
  (sound `a[1]`, marker `a[2]`), 15 = enqueue a command to run at that marker
  (`a[1..7]` = the queued doCommand args: `[0x10F, 8, snd]` queues "start `snd`",
  as `Sound::isSoundInQueue` checks), 16 = clear the queue, 23 = query the queue.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator
from dataclasses import dataclass, field

from migs.scumm_v5 import HEADER, Game, block_at, blocks

PARAM_1, PARAM_2, PARAM_3 = 0x80, 0x40, 0x20


@dataclass(frozen=True)
class Var:
    """A variable operand: `num` (bit 0x8000 = bit var, 0x4000 = local), maybe indexed."""
    num: int
    index: int | Var | None = None

    def __str__(self) -> str:
        kind = "bit" if self.num & 0x8000 else "local" if self.num & 0x4000 else "var"
        n = self.num & 0x0FFF if self.num & 0xC000 else self.num
        return f"{kind}[{n}]" + (f"[{self.index}]" if self.index is not None else "")


Operand = int | Var


@dataclass
class Sub:
    """A sub-op inside an instruction (actorOps, roomOps, print, expression ...)."""
    code: int
    args: list = field(default_factory=list)


@dataclass
class Instr:
    offset: int
    opcode: int
    name: str
    args: list
    end: int


# setupOpcodes (script_v5.cpp), opcode by opcode, 8 a row; "-" = commented out there (not v5).
_TABLE = """
stopObjectCode putActor startMusic getActorRoom isGreaterEqual drawObject getActorElevation setState
isNotEqual faceActor startScript getVerbEntrypoint resourceRoutines walkActorToActor putActorAtObject getObjectState
getObjectOwner animateActor panCameraTo actorOps print actorFromPos getRandomNr and
jumpRelative doSentence move multiply startSound ifClassOfIs walkActorTo isActorInBox
stopMusic putActor getAnimCounter getActorY loadRoomWithEgo pickupObject setVarRange stringOps
equalZero setOwnerOf startScript delayVariable cursorCommand putActorInRoom delay -
matrixOps getInventoryCount setCameraAt roomOps getDist findObject walkActorToObject startObject
isLessEqual doSentence subtract getActorScale stopSound findInventory walkActorTo drawBox
cutscene putActor chainScript getActorX isLess - increment setState
isEqual faceActor startScript getVerbEntrypoint soundKludge walkActorToActor putActorAtObject -
- animateActor actorFollowCamera actorOps setObjectName actorFromPos getActorMoving or
beginOverride doSentence add divide - setClass walkActorTo isActorInBox
freezeScripts putActor stopScript getActorFacing loadRoomWithEgo pickupObject getClosestObjActor getStringWidth
isScriptRunning setOwnerOf startScript debug getActorWidth putActorInRoom stopObjectScript -
lights getActorCostume loadRoom roomOps getDist findObject walkActorToObject startObject
isGreater doSentence verbOps getActorWalkBox isSoundRunning findInventory walkActorTo drawBox
breakHere putActor startMusic getActorRoom isGreaterEqual drawObject getActorElevation setState
isNotEqual faceActor startScript getVerbEntrypoint resourceRoutines walkActorToActor putActorAtObject getObjectState
getObjectOwner animateActor panCameraTo actorOps print actorFromPos getRandomNr and
systemOps doSentence move multiply startSound ifClassOfIs walkActorTo isActorInBox
stopObjectCode putActor getAnimCounter getActorY loadRoomWithEgo pickupObject setVarRange dummy
notEqualZero setOwnerOf startScript saveRestoreVerbs expression putActorInRoom wait -
matrixOps getInventoryCount setCameraAt roomOps getDist findObject walkActorToObject startObject
isLessEqual doSentence subtract getActorScale stopSound findInventory walkActorTo drawBox
endCutscene putActor chainScript getActorX isLess - decrement setState
isEqual faceActor startScript getVerbEntrypoint pseudoRoom walkActorToActor putActorAtObject -
- animateActor actorFollowCamera actorOps setObjectName actorFromPos getActorMoving or
printEgo doSentence add divide - setClass walkActorTo isActorInBox
freezeScripts putActor stopScript getActorFacing loadRoomWithEgo pickupObject getClosestObjActor getStringWidth
isScriptRunning setOwnerOf startScript debug getActorWidth putActorInRoom stopObjectScript -
lights getActorCostume loadRoom roomOps getDist findObject walkActorToObject startObject
isGreater doSentence verbOps getActorWalkBox isSoundRunning findInventory walkActorTo drawBox
"""
OPCODES: dict[int, str] = {op: name for op, name in enumerate(_TABLE.split()) if name != "-"}


class _Reader:
    def __init__(self, code: bytes, pos: int = 0):
        self.code, self.pos = code, pos

    def byte(self) -> int:
        if self.pos >= len(self.code):
            raise ValueError(f"script runs past its end at {self.pos}")
        b = self.code[self.pos]
        self.pos += 1
        return b

    def word(self) -> int:
        if self.pos + 2 > len(self.code):
            raise ValueError(f"script runs past its end at {self.pos}")
        w = struct.unpack_from("<H", self.code, self.pos)[0]
        self.pos += 2
        return w

    def sword(self) -> int:
        w = self.word()
        return w - 0x10000 if w & 0x8000 else w

    def var(self) -> Var:                    # readVar(fetchScriptWord()) / getResultPos
        v = self.word()
        if v & 0x2000:
            a = self.word()
            index: int | Var = Var(a & ~0x2000) if a & 0x2000 else a & 0xFFF
            return Var(v & ~0x2000, index)
        return Var(v)

    def p8(self, op: int, mask: int) -> Operand:     # getVarOrDirectByte
        return self.var() if op & mask else self.byte()

    def p16(self, op: int, mask: int) -> Operand:    # getVarOrDirectWord
        return self.var() if op & mask else self.sword()

    def vararg(self) -> list[Operand]:               # getWordVararg
        out = []
        while (t := self.byte()) != 0xFF:
            out.append(self.p16(t, PARAM_1))
        return out

    def string(self) -> bytes:                       # resStrLen + 1 (the terminating 0)
        start = self.pos
        while (c := self.byte()) != 0:
            if c == 0xFF:
                if self.byte() not in (1, 2, 3, 8):
                    self.byte()
                    self.byte()
        return self.code[start:self.pos - 1]

    def cstring(self) -> bytes:                      # a plain 0-terminated name (roomOps 13/14)
        start = self.pos
        while self.byte() != 0:
            pass
        return self.code[start:self.pos - 1]


def _parse_string(r: _Reader) -> list:               # decodeParseString
    out = []
    while (op := r.byte()) != 0xFF:
        s = op & 0xF
        if s in (0, 3, 8):
            out.append(Sub(op, [r.p16(op, PARAM_1), r.p16(op, PARAM_2)]))
        elif s == 1:
            out.append(Sub(op, [r.p8(op, PARAM_1)]))
        elif s == 2:
            out.append(Sub(op, [r.p16(op, PARAM_1)]))
        elif s in (4, 6, 7):
            out.append(Sub(op, []))
        elif s == 15:
            out.append(Sub(op, [r.string()]))
            return out                               # the text ends the list: no 0xFF
        else:
            raise ValueError(f"decodeParseString: unhandled case {s} at {r.pos - 1}")
    return out


def _operands(r: _Reader, op: int, name: str) -> list:
    """Read one instruction's operands (after its opcode byte), as its o5_ handler does."""
    p8, p16 = r.p8, r.p16
    match name:
        case "stopObjectCode" | "stopMusic" | "breakHere" | "endCutscene" | "dummy":
            return []
        case "putActor" | "walkActorTo":
            return [p8(op, PARAM_1), p16(op, PARAM_2), p16(op, PARAM_3)]
        case "startMusic" | "startSound" | "stopSound" | "actorFollowCamera" | "loadRoom" | \
                "freezeScripts" | "stopScript":
            return [p8(op, PARAM_1)]
        case "getActorRoom" | "getActorElevation" | "getActorFacing" | "getActorMoving" | \
                "getActorScale" | "getActorWalkBox" | "getActorWidth" | "getActorCostume" | \
                "getAnimCounter" | "getInventoryCount" | "getRandomNr" | "isScriptRunning" | \
                "isSoundRunning" | "getStringWidth":
            return [r.var(), p8(op, PARAM_1)]
        case "getActorX" | "getActorY" | "getObjectOwner" | "getObjectState" | "move" | "add" | \
                "subtract" | "multiply" | "divide" | "and" | "or" | "getClosestObjActor":
            return [r.var(), p16(op, PARAM_1)]
        case "increment" | "decrement":
            return [r.var()]
        case "isGreaterEqual" | "isNotEqual" | "isLessEqual" | "isEqual" | "isLess" | "isGreater":
            return [r.var(), p16(op, PARAM_1), r.sword()]
        case "equalZero" | "notEqualZero":
            return [r.var(), r.sword()]
        case "jumpRelative":
            return [r.sword()]
        case "isActorInBox":
            return [p8(op, PARAM_1), p8(op, PARAM_2), r.sword()]
        case "ifClassOfIs":
            obj, classes = p16(op, PARAM_1), []
            while (t := r.byte()) != 0xFF:
                classes.append(p16(t, PARAM_1))
            return [obj, classes, r.sword()]
        case "setClass":
            obj, classes = p16(op, PARAM_1), []
            while (t := r.byte()) != 0xFF:
                classes.append(p16(t, PARAM_1))
            return [obj, classes]
        case "drawObject":
            obj, s = p16(op, PARAM_1), r.byte()
            if s & 0x1F == 1:
                return [obj, Sub(s, [p16(s, PARAM_1), p16(s, PARAM_2)])]
            if s & 0x1F == 2:
                return [obj, Sub(s, [p16(s, PARAM_1)])]
            if s & 0x1F == 0x1F:
                return [obj, Sub(s, [])]
            raise ValueError(f"drawObject: unknown subopcode {s & 0x1F}")
        case "setState" | "setOwnerOf" | "pickupObject":
            return [p16(op, PARAM_1), p8(op, PARAM_2)]
        case "faceActor" | "putActorAtObject" | "walkActorToObject":
            return [p8(op, PARAM_1), p16(op, PARAM_2)]
        case "putActorInRoom" | "animateActor":
            return [p8(op, PARAM_1), p8(op, PARAM_2)]
        case "startScript" | "chainScript":
            return [p8(op, PARAM_1), r.vararg()]
        case "startObject":
            return [p16(op, PARAM_1), p8(op, PARAM_2), r.vararg()]
        case "cutscene" | "soundKludge":
            return [r.vararg()]
        case "getVerbEntrypoint" | "getDist" | "actorFromPos":
            return [r.var(), p16(op, PARAM_1), p16(op, PARAM_2)]
        case "findObject" | "findInventory":
            return [r.var(), p8(op, PARAM_1), p8(op, PARAM_2)]
        case "panCameraTo" | "setCameraAt" | "stopObjectScript" | "debug":
            return [p16(op, PARAM_1)]
        case "walkActorToActor":
            return [p8(op, PARAM_1), p8(op, PARAM_2), r.byte()]
        case "doSentence":
            verb = p8(op, PARAM_1)
            if verb == 0xFE:
                return [verb]
            return [verb, p16(op, PARAM_2), p16(op, PARAM_3)]
        case "drawBox":
            x, y, s = p16(op, PARAM_1), p16(op, PARAM_2), r.byte()
            return [x, y, Sub(s, [p16(s, PARAM_1), p16(s, PARAM_2), p8(s, PARAM_3)])]
        case "loadRoomWithEgo":
            return [p16(op, PARAM_1), p8(op, PARAM_2), r.sword(), r.sword()]
        case "setVarRange":
            res, n = r.var(), r.byte()
            return [res, [r.sword() if op & 0x80 else r.byte() for _ in range(n or 256)]]
        case "delay":
            return [r.byte() | r.byte() << 8 | r.byte() << 16]
        case "delayVariable":
            return [r.var()]
        case "lights":
            return [p8(op, PARAM_1), r.byte(), r.byte()]
        case "beginOverride":
            return [r.byte()]
        case "pseudoRoom":
            res, out = r.byte(), []
            while (j := r.byte()) != 0:
                out.append(j)
            return [res, out]
        case "print":
            return [p8(op, PARAM_1), _parse_string(r)]
        case "printEgo":
            return [_parse_string(r)]
        case "setObjectName":
            return [p16(op, PARAM_1), r.string()]
        case "systemOps":
            s = r.byte()
            if s not in (1, 2, 3):
                raise ValueError(f"systemOps: unknown subopcode {s}")
            return [Sub(s)]
        case "resourceRoutines":
            s = r.byte()
            sub = Sub(s, [] if s == 17 else [p8(s, PARAM_1)])
            o = s & 0x3F
            if o != s & 0x1F:
                raise ValueError(f"resourceRoutines: opcode {s} (FM-Towns only)")
            if o == 20:
                sub.args.append(p16(s, PARAM_2))
            elif not 1 <= o <= 19:
                raise ValueError(f"resourceRoutines: default case {o}")
            return [sub]
        case "cursorCommand":
            s = r.byte()
            match s & 0x1F:
                case 10:
                    return [Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2)])]
                case 11:
                    return [Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2), p8(s, PARAM_3)])]
                case 12 | 13:
                    return [Sub(s, [p8(s, PARAM_1)])]
                case 14:
                    return [Sub(s, [r.vararg()])]
            return [Sub(s)]
        case "matrixOps":
            s = r.byte()
            if s & 0x1F in (1, 2, 3):
                return [Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2)])]
            return [Sub(s)]
        case "saveRestoreVerbs":
            s = r.byte()
            args = [p8(s, PARAM_1), p8(s, PARAM_2), p8(s, PARAM_3)]
            if s not in (1, 2, 3):
                raise ValueError(f"saveRestoreVerbs: unknown subopcode {s}")
            return [Sub(s, args)]
        case "wait":
            s = r.byte()
            match s & 0x1F:
                case 1:
                    return [Sub(s, [p8(s, PARAM_1)])]
                case 2 | 3 | 4:
                    return [Sub(s)]
            raise ValueError(f"wait: unknown subopcode {s & 0x1F}")
        case "stringOps":
            s = r.byte()
            match s & 0x1F:
                case 1:
                    return [Sub(s, [p8(s, PARAM_1), r.string()])]
                case 2 | 5:
                    return [Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2)])]
                case 3:
                    return [Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2), p8(s, PARAM_3)])]
                case 4:
                    return [Sub(s, [r.var(), p8(s, PARAM_1), p8(s, PARAM_2)])]
            return [Sub(s)]
        case "expression":
            res, items = r.var(), []
            while (s := r.byte()) != 0xFF:
                match s & 0x1F:
                    case 1:
                        items.append(Sub(s, [p16(s, PARAM_1)]))
                    case 6:                          # a nested instruction; its result is var 0
                        items.append(Sub(s, [_instr(r)]))
                    case _:
                        items.append(Sub(s))
            return [res, items]
        case "actorOps":
            return [p8(op, PARAM_1), _actor_ops(r)]
        case "verbOps":
            return [p8(op, PARAM_1), _verb_ops(r)]
        case "roomOps":
            return [_room_ops(r)]
    raise AssertionError(f"no operand reader for {name}")


def _actor_ops(r: _Reader) -> list[Sub]:
    out = []
    while (s := r.byte()) != 0xFF:
        p8, p16 = r.p8, r.p16
        match s & 0x1F:
            case 0 | 1 | 3 | 4 | 6 | 12 | 14 | 16 | 19 | 22 | 23:
                out.append(Sub(s, [p8(s, PARAM_1)]))
            case 2 | 5 | 11 | 17:
                out.append(Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2)]))
            case 7:
                out.append(Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2), p8(s, PARAM_3)]))
            case 9:
                out.append(Sub(s, [p16(s, PARAM_1)]))
            case 8 | 10 | 18 | 20 | 21:
                out.append(Sub(s))
            case 13:
                out.append(Sub(s, [r.string()]))
            case _:
                raise ValueError(f"actorOps: default case {s & 0x1F}")
    return out


def _verb_ops(r: _Reader) -> list[Sub]:
    out = []
    while (s := r.byte()) != 0xFF:
        p8, p16 = r.p8, r.p16
        match s & 0x1F:
            case 1 | 20:
                out.append(Sub(s, [p16(s, PARAM_1)]))
            case 2:
                out.append(Sub(s, [r.string()]))
            case 3 | 4 | 16 | 18 | 23:
                out.append(Sub(s, [p8(s, PARAM_1)]))
            case 5:
                out.append(Sub(s, [p16(s, PARAM_1), p16(s, PARAM_2)]))
            case 6 | 7 | 8 | 9 | 17 | 19:
                out.append(Sub(s))
            case 22:
                out.append(Sub(s, [p16(s, PARAM_1), p8(s, PARAM_2)]))
            case _:
                raise ValueError(f"verbOps: unknown subopcode {s & 0x1F}")
    return out


def _room_ops(r: _Reader) -> Sub:
    s = r.byte()
    p8, p16 = r.p8, r.p16
    match s & 0x1F:
        case 1 | 3:
            return Sub(s, [p16(s, PARAM_1), p16(s, PARAM_2)])
        case 4 | 11 | 12:                            # three words, a second sub-op byte, then bytes
            a = [p16(s, PARAM_1), p16(s, PARAM_2), p16(s, PARAM_3)]
            s2 = r.byte()
            return Sub(s, a + [Sub(s2, [p8(s2, PARAM_1)] + ([] if s & 0x1F == 4 else [p8(s2, PARAM_2)]))])
        case 5 | 6:
            return Sub(s)
        case 7:
            a = [p8(s, PARAM_1), p8(s, PARAM_2)]
            s2 = r.byte()
            b = [p8(s2, PARAM_1), p8(s2, PARAM_2)]
            s3 = r.byte()
            return Sub(s, a + [Sub(s2, b), Sub(s3, [p8(s3, PARAM_2)])])
        case 8:
            return Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2), p8(s, PARAM_3)])
        case 9 | 16:
            return Sub(s, [p8(s, PARAM_1), p8(s, PARAM_2)])
        case 10:
            return Sub(s, [p16(s, PARAM_1)])
        case 13 | 14:
            return Sub(s, [p8(s, PARAM_1), r.cstring()])
        case 15:
            a = p8(s, PARAM_1)
            s2 = r.byte()
            b = [p8(s2, PARAM_1), p8(s2, PARAM_2)]
            s3 = r.byte()
            return Sub(s, [a, Sub(s2, b), Sub(s3, [p8(s3, PARAM_1)])])
    raise ValueError(f"roomOps: unknown subopcode {s & 0x1F}")


def _instr(r: _Reader) -> Instr:
    at = r.pos
    op = r.byte()
    name = OPCODES.get(op)
    if name is None:
        raise ValueError(f"unknown opcode 0x{op:02x} at {at}")
    args = _operands(r, op, name)
    return Instr(at, op, name, args, r.pos)


def decode(code: bytes, start: int = 0) -> Iterator[Instr]:
    """Every instruction from `start` to the end of `code`. Raises ValueError on an unknown
    opcode or sub-op, or an instruction that runs past the end."""
    r = _Reader(code, start)
    while r.pos < len(code):
        yield _instr(r)


# --- sound calls -------------------------------------------------------------------------

# o5_resourceRoutines sub-ops that name a sound (resType[op - 1] etc. in script_v5.cpp)
_RES_SOUND = {2: "load", 6: "nuke", 10: "lock", 14: "unlock"}
# iMUSE doCommand, param 0 (imuse/imuse.cpp doCommand_internal)
_KLUDGE0 = {8: "start", 9: "stop", 10: "stopAll", 11: "stopAll", 13: "status"}


@dataclass
class SoundCall:
    offset: int
    handler: str                 # startMusic, startSound, stopSound, stopMusic, isSoundRunning,
                                 # soundKludge, resourceRoutines
    action: str                  # start, stop, stopAll, status, load, nuke, lock, unlock;
                                 # soundKludge: queueStart, queueEnd, queue<cmd> (a queued
                                 # command), player<cmd>, trigger, queue-op<cmd>, flush, imuse<cmd>
    sound: Operand | None        # an int when constant, a Var when not, None when none
    args: list[Operand] = field(default_factory=list)   # soundKludge's whole list

    @property
    def is_start(self) -> bool:
        return self.action in ("start", "queueStart")


def _kludge(off: int, args: list[Operand]) -> SoundCall:
    a0 = args[0] if args else None
    if not isinstance(a0, int):
        return SoundCall(off, "soundKludge", "imuse", args[1] if len(args) > 1 else None, args)
    if a0 == -1:
        return SoundCall(off, "soundKludge", "flush", None, args)
    param, cmd = (a0 >> 8) & 0xFF, a0 & 0xFF
    arg = lambda i: args[i] if len(args) > i else None          # noqa: E731
    if param == 0:
        act = _KLUDGE0.get(cmd, f"imuse{cmd}")
        return SoundCall(off, "soundKludge", act, arg(1) if act in ("start", "stop", "status") else None, args)
    if param == 1:
        if cmd == 15:                                # enqueue_command(a[1..7])
            if arg(1) == 8:
                return SoundCall(off, "soundKludge", "queueStart", arg(2), args)
            if arg(1) == -1:                         # ends the commands queued at a trigger
                return SoundCall(off, "soundKludge", "queueEnd", None, args)
            return SoundCall(off, "soundKludge", f"queue{arg(1)}", arg(2), args)
        if cmd == 14:
            return SoundCall(off, "soundKludge", "trigger", arg(1), args)
        if cmd in (16, 23, 24):
            return SoundCall(off, "soundKludge", f"queue-op{cmd}", None, args)
        return SoundCall(off, "soundKludge", f"player{cmd}", arg(1), args)
    return SoundCall(off, "soundKludge", f"imuse{a0}", None, args)


def _walk(instrs) -> Iterator[Instr]:
    for i in instrs:
        yield i
        if i.name == "expression":
            for s in i.args[1]:
                if s.code & 0x1F == 6:
                    yield from _walk(s.args)


def sound_calls(code: bytes | list[Instr]) -> list[SoundCall]:
    """The sound-related instructions in a script (bytecode or decoded), nested ones included."""
    instrs = list(decode(code)) if isinstance(code, (bytes, bytearray)) else code
    out = []
    for i in _walk(instrs):
        match i.name:
            case "startMusic" | "startSound":
                out.append(SoundCall(i.offset, i.name, "start", i.args[0]))
            case "stopSound":
                out.append(SoundCall(i.offset, i.name, "stop", i.args[0]))
            case "stopMusic":
                out.append(SoundCall(i.offset, i.name, "stopAll", None))
            case "isSoundRunning":
                out.append(SoundCall(i.offset, i.name, "status", i.args[1]))
            case "soundKludge":
                out.append(_kludge(i.offset, i.args[0]))
            case "resourceRoutines":
                s = i.args[0]
                if (act := _RES_SOUND.get(s.code & 0x3F)):
                    out.append(SoundCall(i.offset, i.name, act, s.args[0]))
    return out


# --- scripts in a game -------------------------------------------------------------------

@dataclass
class ScriptBlock:
    room: int
    kind: str                    # SCRP, LSCR, ENCD, EXCD, VERB
    ident: int | tuple | None    # script number; object number (VERB); None (ENCD/EXCD)
    code: bytes
    offset: int                  # of the code in the data file
    entries: dict[int, int] = field(default_factory=dict)   # VERB: verb -> offset into code

    def __iter__(self):          # (room, kind, ident, code)
        return iter((self.room, self.kind, self.ident, self.code))


def _scripts_by_offset(game: Game) -> dict[int, int]:
    out = {}
    for n, (room, rel) in enumerate(game.scripts):
        if room:
            out[game.rooms[room] + rel] = n
    return out


def _obcd(game: Game, room: int, b) -> Iterator[ScriptBlock]:
    d = game.data
    obj, verb = None, None
    for c in blocks(d, b.offset + HEADER, b.end):
        if c.tag == b"CDHD":
            obj = struct.unpack_from("<H", d, c.offset + HEADER)[0]
        elif c.tag == b"VERB":
            verb = c
    if verb is None:
        return
    p, entries = verb.offset + HEADER, {}
    while d[p]:                                      # (verb, uint16 LE offset from VERB's start)
        entries[d[p]] = struct.unpack_from("<H", d, p + 1)[0]
        p += 3
    p += 1
    start = p - verb.offset
    yield ScriptBlock(room, "VERB", obj, d[p:verb.end], p,
                      {v: o - start for v, o in entries.items()})


def script_blocks(game: Game) -> Iterator[ScriptBlock]:
    """Every script in the game: global `SCRP`, and each room's `LSCR`, `ENCD`, `EXCD` and
    object `VERB` code, with the room whose `LFLF` holds it."""
    d = game.data
    room_at = {off: room for room, off in game.rooms.items()}
    scrp = _scripts_by_offset(game)
    lecf = block_at(d, 0)
    for lf in blocks(d, HEADER, lecf.end):
        if lf.tag != b"LFLF":
            continue
        room = None
        children = list(blocks(d, lf.offset + HEADER, lf.end))
        for c in children:
            if c.tag == b"ROOM":
                room = room_at.get(c.offset)
        for c in children:
            body = c.offset + HEADER
            if c.tag == b"SCRP":
                yield ScriptBlock(room, "SCRP", scrp.get(c.offset), d[body:c.end], body)
            elif c.tag == b"ROOM":
                for rb in blocks(d, body, c.end):
                    rbody = rb.offset + HEADER
                    if rb.tag in (b"ENCD", b"EXCD"):
                        yield ScriptBlock(room, rb.tag.decode(), None, d[rbody:rb.end], rbody)
                    elif rb.tag == b"LSCR":
                        yield ScriptBlock(room, "LSCR", d[rbody], d[rbody + 1:rb.end], rbody + 1)
                    elif rb.tag == b"OBCD":
                        yield from _obcd(game, room, rb)
