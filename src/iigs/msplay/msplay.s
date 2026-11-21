* SPDX-License-Identifier: GPL-3.0-or-later
*
* MSPLAY: a text-screen MIDI Synth player for the Apple IIGS.
*
* Launched by GS/OS as *:System:Start. It reads *:MSPLAY.IDX (written by `msdisk`,
* src/migs/msdisk.py: folders, their sequences, titles, loop flags), and plays a sequence
* the way synthfile's LoadAndPlay does (docs/iigs-midisynth.md, "Playing a sequence"),
* loading a sequence's instrument bank and waves only when it names a different bank.
*
* Keys: Up/Down choose, Return play, Space stop, Tab/Left/Right folder, L loop on/off.
* A mailbox (signature "MSPLAYMB", below) lets a debugger drive it: see `mb_cmd`.
*
* Assembled by Merlin32 (just fetch-merlin32; link file msplay.lnk.s).

                rel
                xc
                xc
                mx    %00

Tool            mac
                ldx   #]1
                jsl   $E10000
                <<<

GSOS            mac
                jsl   $E100A8
                dw    ]1
                adrl  ]2
                <<<

* direct page (the one GS/OS gives the application)
ptr0            equ   $00             ; long scratch pointer
ptr1            equ   $04
scr             equ   $08             ; screen byte pointer (long)
idx             equ   $0C             ; index data (long)
seqp            equ   $10             ; sequence file data (long)
wavp            equ   $14             ; 64 KB wave buffer (long)
tmp             equ   $18
tmp2            equ   $1A
tmp3            equ   $1C

ROWS_TOP        equ   3               ; first song row
ROWS_N          equ   18              ; song rows on screen
ROW_STATUS      equ   22
ROW_HELP        equ   23
SONG_REC        equ   64              ; bytes per song record in MSPLAY.IDX
FOLDER_HEAD     equ   18              ; name (16) + count (2)
MAX_FOLDERS     equ   16

*-------------------------------------------------------------------------------
main            phk
                plb
                phk                   ; our bank, for the long path pointer the GS/OS calls take
                phk
                pla
                and   #$00FF
                sta   o_path+2
                jsr   screen_init
                jsr   startup
                jsr   load_index
                jsr   draw_all
:loop           jsr   poll_mailbox
                jsr   poll_key
                jsr   check_end
                jsr   tick
                bra   :loop

*-------------------------------------------------------------------------------
* Tool start-up (ERS 5): Tool Locator, Memory Manager, Misc Tools, Sound Tools
* (one page of bank 0 as its direct page), Tool035 MIDI Synth.
startup         Tool  $0201           ; TLStartUp
                pha
                Tool  $0202           ; MMStartUp
                pla
                sta   userid
                Tool  $0203           ; MTStartUp

                lda   #0
                ldx   #$0100
                ldy   #$C015          ; locked, fixed, page-aligned, no bank cross, bank 0
                jsr   new_handle
                bcc   :dp
                ldx   #m_nh
                jmp   fatal
:dp             lda   [ptr0]          ; deref: master pointer low word = the page in bank 0
                pha
                Tool  $0208           ; SoundStartUp
                bcc   :tool
                ldx   #m_snd
                jmp   fatal

:tool           pea   35
                pea   0
                Tool  $0F01           ; LoadOneTool(35, any version)
                bcc   :ms
                ldx   #m_load
                jmp   fatal
:ms             Tool  $0223           ; MSStartUp
                bcc   :mode
                ldx   #m_ms
                jmp   fatal

:mode           pea   2
                Tool  $0A23           ; SetMIDIMode(Multi)
                pea   0
                pea   0
                Tool  $1323           ; SetMIDIPort(off, off): no MIDI driver, errors ignored
                pea   0
                pea   0
                pea   0
                pea   0
                Tool  $1E23           ; SetMetro(default volume, frequency, wave)
                pea   ^callbacks
                pea   callbacks
                Tool  $1723           ; SetCallBack

                lda   #1              ; the 64 KB wave buffer
                ldx   #0
                ldy   #$C000          ; locked, fixed
                jsr   new_handle
                bcc   :wav
                ldx   #m_nh
                jmp   fatal
:wav            lda   [ptr0]
                sta   wavp
                ldy   #2
                lda   [ptr0],y
                sta   wavp+2
                rts

* new_handle: size A (high word), X (low word), attributes Y. Returns the handle in ptr0,
* carry set and the error in A on failure.
new_handle      sta   tmp
                stx   tmp2
                sty   tmp3
                pha                   ; result
                pha
                lda   tmp
                pha
                lda   tmp2
                pha
                lda   userid
                pha
                lda   tmp3
                pha
                pea   0
                pea   0
                Tool  $0902           ; NewHandle
                tay
                pla
                sta   ptr0
                pla
                sta   ptr0+2
                tya
                rts

* fatal: show the message at X (Pascal string) and the error in A, and stop here.
fatal           sta   lasterr
                sta   mb_error
                phx
                lda   #ROW_STATUS
                jsr   goto_row
                lda   #1
                sta   inverse
                ldx   #m_fatal
                jsr   puts
                plx
                jsr   puts
                lda   lasterr
                jsr   puthex
                jsr   clear_eol
                lda   #$FFFF
                sta   mb_state
:hang           bra   :hang

*-------------------------------------------------------------------------------
* MSPLAY.IDX: "MSPI", version, folder count, then per folder: name (Pascal, 16 bytes),
* song count (word), songs (SONG_REC bytes each: file name (Pascal, 16), flags (bit 0:
* loops in the game), seconds, title (Pascal, 32), padding).
load_index      ldx   #p_index
                jsr   read_file       ; whole file -> handle, data at ptr1
                bcc   :ok
                ldx   #m_noidx
                jmp   fatal
:ok             lda   ptr1
                sta   idx
                lda   ptr1+2
                sta   idx+2
                ldy   #6
                lda   [idx],y
                cmp   #MAX_FOLDERS+1
                bcc   :n
                lda   #MAX_FOLDERS
:n              sta   nfolders
                ldx   #0              ; X = folder * 2
                ldy   #8              ; Y = record offset
:f              txa
                lsr
                cmp   nfolders
                bcs   :done
                tya
                sta   folder_off,x
                clc
                adc   #16
                tay
                lda   [idx],y         ; song count
                sta   folder_cnt,x
                asl                   ; Y += 2 + count * 64
                asl
                asl
                asl
                asl
                asl
                clc
                adc   #2
                sta   tmp
                tya
                clc
                adc   tmp
                tay
                inx
                inx
                bra   :f
:done           rts

* song_off: A = song index in the current folder -> A = its record offset in the index.
song_off        asl
                asl
                asl
                asl
                asl
                asl
                clc
                adc   #FOLDER_HEAD
                sta   tmp
                lda   folder
                asl
                tax
                lda   folder_off,x
                clc
                adc   tmp
                rts

cur_count       lda   folder
                asl
                tax
                lda   folder_cnt,x
                rts

*-------------------------------------------------------------------------------
* Files. Paths are GS/OS strings built in `path`: "*:" + folder + ":" + name.

* read_file: path at X (GS/OS string in this bank) -> a new handle holding the whole
* file, data pointer in ptr1, length in filelen. Carry set, A = error on failure.
read_file       stx   o_path
                GSOS  $2010;o_parm    ; Open
                bcc   :eof
                rts
:eof            lda   o_ref
                sta   e_ref
                sta   r_ref
                sta   c_ref
                GSOS  $2019;e_parm    ; GetEOF
                bcs   :close
                lda   e_eof
                sta   filelen
                lda   e_eof+2
                sta   filelen+2
                lda   e_eof+2
                ldx   e_eof
                ldy   #$C000
                jsr   new_handle
                bcs   :close
                lda   [ptr0]
                sta   ptr1
                sta   r_buf
                ldy   #2
                lda   [ptr0],y
                sta   ptr1+2
                sta   r_buf+2
                lda   ptr0
                sta   lasth
                lda   ptr0+2
                sta   lasth+2
                lda   filelen
                sta   r_req
                lda   filelen+2
                sta   r_req+2
                GSOS  $2012;r_parm    ; Read
:close          php
                pha
                GSOS  $2014;c_parm    ; Close
                pla
                plp
                rts

* read_into: path at X -> read `r_req` bytes from offset `m_disp` into r_buf.
read_into       stx   o_path
                GSOS  $2010;o_parm
                bcc   :mark
                rts
:mark           lda   o_ref
                sta   m_ref
                sta   r_ref
                sta   c_ref
                GSOS  $2016;m_parm    ; SetMark
                bcs   :close
                GSOS  $2012;r_parm
:close          php
                pha
                GSOS  $2014;c_parm
                pla
                plp
                rts

* make_path: folder name (index Pascal string at idx+Y) and file name (Pascal string at X
* in this bank) -> `path`.
make_path       stx   tmp3
                sep   #$20
                mx    %10
                lda   #'*'
                sta   path+2
                lda   #':'
                sta   path+3
                ldx   #4
                lda   [idx],y         ; folder name length
                sta   tmp
:fn             iny
                lda   tmp
                beq   :sep
                lda   [idx],y
                sta   path,x
                inx
                dec   tmp
                bra   :fn
:sep            lda   #':'
                sta   path,x
                inx
                ldy   tmp3
                lda   !0,y             ; file name length
                sta   tmp
:n              iny
                lda   tmp
                beq   :end
                lda   !0,y
                sta   path,x
                inx
                dec   tmp
                bra   :n
:end            rep   #$20
                mx    %00
                txa
                sec
                sbc   #2
                sta   path
                rts

* folder_name_y: Y = current folder's record offset (its name is first).
folder_name_y   lda   folder
                asl
                tax
                ldy   folder_off,x
                rts

*-------------------------------------------------------------------------------
* Playing.

stop            lda   playing
                beq   :kill
                stz   sp_flags
                pea   ^seqrec
                pea   seqrec
                Tool  $1523           ; SeqPlayer(stop)
:kill           Tool  $0D23           ; KillAllNotes
                stz   playing
                stz   mb_state
                rts

* play: A = song index in the current folder.
play            sta   cursong
                sta   mb_song
                jsr   stop
                lda   #2
                sta   mb_state        ; loading
                ldx   #m_loading
                jsr   status_msg

                lda   cursong         ; the song's file name -> fname
                jsr   song_off
                tay
                ldx   #fname
                jsr   copy_pstr
                jsr   folder_name_y
                ldx   #fname
                jsr   make_path
                lda   seqh            ; free the last sequence
                ora   seqh+2
                beq   :read
                lda   seqh+2
                pha
                lda   seqh
                pha
                Tool  $1002           ; DisposeHandle
:read           ldx   #path
                jsr   read_file
                bcc   :got
                ldx   #m_eseq
                jmp   play_err
:got            lda   lasth
                sta   seqh
                lda   lasth+2
                sta   seqh+2
                lda   ptr1
                sta   seqp
                lda   ptr1+2
                sta   seqp+2

                ldy   #$18            ; the bank this sequence names
                ldx   #want_bank
                jsr   copy_pstr_seq
                jsr   same_bank
                beq   :init
                jsr   load_bank
                bcc   :init
                jmp   play_err

:init           ldy   #$190           ; ticks per beat
                lda   [seqp],y
                pha
                Tool  $1923           ; SetBeat
                ldy   #$18A           ; tempo: half-note BPM
                lda   [seqp],y
                asl
                sec
                sbc   #10
                pha
                Tool  $1623           ; SetTempo(quarter BPM - 10)
                stz   tmp2            ; track
:trk            lda   tmp2
                asl
                clc
                adc   #$148           ; t_channel
                tay
                lda   tmp2
                pha
                lda   [seqp],y
                pha
                Tool  $1023           ; TrackToChan
                lda   tmp2
                asl
                clc
                adc   #$168           ; t_play
                tay
                lda   tmp2
                pha
                lda   [seqp],y
                pha
                Tool  $0F23           ; SetPlayTrack
                lda   tmp2
                asl
                clc
                adc   #$192           ; t_out
                tay
                lda   tmp2
                pha
                lda   [seqp],y
                pha
                Tool  $2623           ; SetTrackOut
                inc   tmp2
                lda   tmp2
                cmp   #16
                bcc   :trk
                Tool  $0D23           ; KillAllNotes
                stz   tmp2
:vol            lda   tmp2
                asl
                clc
                adc   #$128           ; c_volume
                tay
                pea   0               ; to the synthesizer
                pea   2               ; two data bytes
                lda   tmp2
                clc
                adc   #$B0
                pha
                pea   7               ; CC7 volume
                lda   [seqp],y
                pha
                Tool  $1A23           ; MIDIMessage
                inc   tmp2
                lda   tmp2
                cmp   #16
                bcc   :vol
                jmp   start_seq

* start_seq: (re)start the loaded sequence from its first item.
start_seq       ldy   #6              ; sequence data offset
                lda   [seqp],y
                clc
                adc   seqp
                sta   sp_buf
                lda   seqp+2
                adc   #0
                sta   sp_buf+2
                lda   #$0100          ; play
                sta   sp_flags
                stz   seqended
                pea   ^seqrec
                pea   seqrec
                Tool  $1523           ; SeqPlayer
                bcc   :ok
                ldx   #m_eplay
                jmp   play_err
:ok             lda   #1
                sta   playing
                sta   mb_state
                stz   secs
                stz   subticks
                inc   mb_plays
                jsr   draw_status
                rts

play_err        sta   lasterr
                sta   mb_error
                stz   playing
                lda   #3
                sta   mb_state
                phx
                lda   #ROW_STATUS
                jsr   goto_row
                lda   #1
                sta   inverse
                plx
                jsr   puts
                ldx   #m_err
                jsr   puts
                lda   lasterr
                jsr   puthex
                stz   inverse
                jsr   clear_eol
                rts

* same_bank: Z set if want_bank equals loaded_bank.
same_bank       sep   #$20
                mx    %10
                ldx   #0
                lda   want_bank
                inc
                sta   tmp
:c              lda   want_bank,x
                cmp   loaded_bank,x
                bne   :ne
                inx
                cpx   tmp
                bcc   :c
                rep   #$20
                mx    %00
                lda   #0
                rts
:ne             rep   #$20
                mx    %00
                lda   #1
                rts

* load_bank: want_bank (same folder) -> instruments and DOC RAM. Carry set, X = message.
load_bank       stz   loaded_bank     ; nothing valid while loading
                jsr   folder_name_y
                ldx   #want_bank
                jsr   make_path
                lda   #^bnkbuf        ; the 5632-byte bank file -> bnkbuf
                sta   r_buf+2
                lda   #bnkbuf
                sta   r_buf
                lda   #5632
                sta   r_req
                stz   r_req+2
                stz   m_disp
                stz   m_disp+2
                ldx   #path
                jsr   read_into
                bcc   :wav
                ldx   #m_ebnk
                rts
:wav            sep   #$20            ; the wave file named at bnkbuf+$18
                mx    %10
                ldx   #0
                lda   bnkbuf+$18
                inc
                sta   tmp
:cp             lda   bnkbuf+$18,x
                sta   wname,x
                inx
                cpx   tmp
                bcc   :cp
                rep   #$20
                mx    %00
                jsr   folder_name_y
                ldx   #wname
                jsr   make_path
                lda   wavp
                sta   r_buf
                lda   wavp+2
                sta   r_buf+2
                stz   r_req
                lda   #1
                sta   r_req+2         ; 65536 bytes
                lda   #$0900
                sta   m_disp
                ldx   #path
                jsr   read_into
                bcc   :doc
                ldx   #m_ewav
                rts
:doc            php
                sei
                lda   wavp+2
                pha
                lda   wavp
                pha
                pea   0               ; DOC address
                pea   $FFFF           ; byte count (as synthfile)
                Tool  $0908           ; WriteRamBlock
                plp
                stz   tmp2            ; instrument
                lda   #bnkbuf+$400
                sta   tmp3
:ins            pea   ^bnkbuf
                lda   tmp3
                pha
                lda   tmp2
                pha
                Tool  $1423           ; SetInstrument
                lda   tmp3
                clc
                adc   #288
                sta   tmp3
                inc   tmp2
                lda   tmp2
                cmp   #16
                bcc   :ins
                sep   #$20
                mx    %10
                ldx   #0
                lda   want_bank
                inc
                sta   tmp
:nm             lda   want_bank,x
                sta   loaded_bank,x
                inx
                cpx   tmp
                bcc   :nm
                rep   #$20
                mx    %00
                inc   mb_banks
                clc
                rts

* copy_pstr: index Pascal string at idx+Y -> this bank at X (16 bytes at most).
copy_pstr       sep   #$20
                mx    %10
                lda   [idx],y
                and   #$0F
                sta   !0,x
                sta   tmp
:c              lda   tmp
                beq   :d
                iny
                inx
                lda   [idx],y
                sta   !0,x
                dec   tmp
                bra   :c
:d              rep   #$20
                mx    %00
                rts

* copy_pstr_seq: the same from the sequence file (seqp+Y).
copy_pstr_seq   sep   #$20
                mx    %10
                lda   [seqp],y
                and   #$0F
                sta   !0,x
                sta   tmp
:c              lda   tmp
                beq   :d
                iny
                inx
                lda   [seqp],y
                sta   !0,x
                dec   tmp
                bra   :c
:d              rep   #$20
                mx    %00
                rts

* check_end: the EndSeq call-back set `seqended`; loop or stop.
check_end       lda   seqended
                beq   :x
                stz   seqended
                lda   playing
                beq   :x
                lda   loop
                beq   :stop
                jsr   cur_flags
                and   #1
                beq   :stop
                jmp   start_seq
:stop           jsr   stop
                jsr   draw_status
:x              rts

cur_flags       lda   cursong
                jsr   song_off
                clc
                adc   #16
                tay
                lda   [idx],y
                rts

* tick: seconds played, from the 60 Hz tick count.
tick            pha
                pha
                Tool  $2503           ; GetTick
                pla
                tax
                pla
                txa
                sec
                sbc   lasttick
                stx   lasttick
                ldx   playing
                beq   :x
                clc
                adc   subticks
:s              cmp   #60
                bcc   :keep
                sbc   #60
                inc   secs
                bra   :s
:keep           sta   subticks
                lda   secs
                cmp   mb_secs
                beq   :x
                sta   mb_secs
                jsr   draw_status
:x              rts

*-------------------------------------------------------------------------------
* Call-backs: interrupt time, 16-bit native, restore B and D, RTL (ERS 26).
endseq          phb
                phk
                plb
                lda   #1
                sta   seqended
                plb
                rtl

callbacks       adrl  endseq          ; EndSeq
                ds    52              ; the rest unused

*-------------------------------------------------------------------------------
* Input.

poll_key        sep   #$20
                mx    %10
                ldal  $E0C000
                bmi   :key
                rep   #$20
                mx    %00
                rts
                mx    %10             ; reached from the bmi above, still 8-bit
:key            stal  $E0C010
                and   #$7F
                rep   #$20
                mx    %00
                and   #$FF
                cmp   #'a'
                bcc   :uc
                cmp   #'z'+1
                bcs   :uc
                sbc   #$1F            ; carry clear: subtract $20
:uc             cmp   #$0B            ; up
                beq   :up
                cmp   #$0A            ; down
                beq   :down
                cmp   #$0D
                beq   :ret
                cmp   #' '
                beq   :space
                cmp   #$1B
                beq   :space
                cmp   #$09            ; tab
                beq   :right
                cmp   #$15            ; right arrow
                beq   :right
                cmp   #$08            ; left arrow
                beq   :left
                cmp   #'L'
                beq   :loop
                rts
:up             lda   sel
                beq   :r
                dec   sel
                jmp   draw_list
:down           jsr   cur_count
                dec
                cmp   sel
                beq   :r
                bcc   :r
                inc   sel
                jmp   draw_list
:ret            lda   sel
                jmp   play
:space          jsr   stop
                jmp   draw_status
:right          lda   folder
                inc
                cmp   nfolders
                bcc   :setf
                lda   #0
                bra   :setf
:left           lda   folder
                bne   :dec
                lda   nfolders
:dec            dec
:setf           jsr   set_folder
                jmp   draw_all
:loop           lda   loop
                eor   #1
                sta   loop
                jmp   draw_help
:r              rts

set_folder      sta   folder
                sta   mb_folder
                stz   loaded_bank     ; per-song banks have the same names in every folder (MI150.BNK):
                                      ; the DOC and instruments hold the old folder's, so reload
                stz   sel
                stz   top
                rts

* The mailbox: a debugger writes mb_arg, then mb_cmd (1 play song mb_arg of the current
* folder, 2 stop, 3 choose folder mb_arg, 4 loop off/on = mb_arg). Cleared when done.
poll_mailbox    lda   mb_cmd
                bne   :cmd
                rts
:cmd            stz   mb_cmd
                cmp   #1
                bne   :c2
                lda   mb_arg
                sta   sel
                jsr   play
                jmp   draw_list
:c2             cmp   #2
                bne   :c3
                jsr   stop
                jmp   draw_status
:c3             cmp   #3
                bne   :c4
                lda   mb_arg
                cmp   nfolders
                bcs   :x
                jsr   set_folder
                jmp   draw_all
:c4             cmp   #4
                bne   :x
                lda   mb_arg
                sta   loop
                jmp   draw_help
:x              rts

*-------------------------------------------------------------------------------
* Screen: 80-column text written straight to the text page (even columns in bank $E1,
* odd in $E0), ALTCHARSET on so lower case shows.

screen_init     sep   #$20
                mx    %10
                ldal  $E0C029
                and   #$7F            ; super hi-res off
                stal  $E0C029
                lda   #0
                stal  $E0C000         ; 80STORE off
                stal  $E0C00D         ; 80 columns
                stal  $E0C00F         ; alternate character set
                stal  $E0C051         ; text
                stal  $E0C054         ; page 1
                lda   #$F0
                stal  $E0C022         ; white on black
                rep   #$20
                mx    %00
                stz   inverse
                ldx   #0
:r              txa
                jsr   goto_row
                phx
                jsr   clear_eol
                plx
                inx
                cpx   #24
                bcc   :r
                rts

* goto_row: A = row; column 0.
goto_row        asl
                tay
                lda   linetab,y
                sta   rowbase
                stz   col
                rts

* putc: A = ASCII character at (row, col); col + 1.
putc            and   #$7F
                ldy   inverse
                beq   :norm
                cmp   #$40
                bcc   :out            ; inverse $20-$3F as is
                cmp   #$60
                bcs   :out            ; inverse lower case $60-$7F (alternate set)
                sbc   #$3F            ; carry clear: $40-$5F -> $00-$1F
                bra   :out
:norm           ora   #$80
:out            sta   tmp
                lda   col
                cmp   #80
                bcs   :x
                lsr                   ; carry = odd column
                php
                clc
                adc   rowbase
                sta   scr
                lda   #$E1            ; even columns: auxiliary memory
                plp
                bcc   :b
                lda   #$E0
:b              sta   scr+2
                sep   #$20
                mx    %10
                lda   tmp
                sta   [scr]
                rep   #$20
                mx    %00
                inc   col
:x              rts

* puts: Pascal string at X (this bank).
puts            sep   #$20
                mx    %10
                lda   !0,x
                sta   tmp2
                rep   #$20
                mx    %00
                lda   tmp2
                and   #$FF
                sta   tmp2
:c              lda   tmp2
                beq   :x
                inx
                lda   !0,x
                and   #$FF
                phx
                jsr   putc
                plx
                dec   tmp2
                bra   :c
:x              rts

clear_eol       lda   col
                cmp   #80
                bcs   :x
                lda   #' '
                jsr   putc
                bra   clear_eol
:x              rts

* puthex: A as four hex digits.
puthex          sta   tmp3
                ldx   #4
:d              lda   tmp3
                xba
                lsr
                lsr
                lsr
                lsr
                and   #$0F
                tay
                lda   hexdig,y
                and   #$FF
                phx
                jsr   putc
                plx
                lda   tmp3
                asl
                asl
                asl
                asl
                sta   tmp3
                dex
                bne   :d
                rts

* putdec2: A (0-99) as two digits.
putdec2         ldx   #0
:t              cmp   #10
                bcc   :o
                sbc   #10
                inx
                bra   :t
:o              pha
                txa
                clc
                adc   #'0'
                jsr   putc
                pla
                clc
                adc   #'0'
                jmp   putc

* puttime: A seconds as m:ss.
puttime         ldx   #0
:m              cmp   #60
                bcc   :s
                sbc   #60
                inx
                bra   :m
:s              pha
                txa
                cmp   #10
                bcc   :one
                jsr   putdec2
                bra   :colon
:one            clc
                adc   #'0'
                jsr   putc
:colon          lda   #':'
                jsr   putc
                pla
                jmp   putdec2

* put_idx: index Pascal string at idx+Y, padded with spaces to A columns.
put_idx         sta   tmp3
                phy
                ldx   #fname
                jsr   copy_pstr_any
                ply
                ldx   #fname
                jsr   puts
                lda   fname
                and   #$FF
:p              cmp   tmp3
                bcs   :x
                pha
                lda   #' '
                jsr   putc
                pla
                inc
                bra   :p
:x              rts

* copy_pstr_any: like copy_pstr but up to 31 characters (titles).
copy_pstr_any   sep   #$20
                mx    %10
                lda   [idx],y
                and   #$1F
                sta   !0,x
                sta   tmp
:c              lda   tmp
                beq   :d
                iny
                inx
                lda   [idx],y
                sta   !0,x
                dec   tmp
                bra   :c
:d              rep   #$20
                mx    %00
                rts

status_msg      phx
                lda   #ROW_STATUS
                jsr   goto_row
                stz   inverse
                plx
                jsr   puts
                jmp   clear_eol

*-------------------------------------------------------------------------------
draw_all        lda   #0
                jsr   goto_row
                lda   #1
                sta   inverse
                ldx   #m_title
                jsr   puts
                jsr   clear_eol
                stz   inverse
                lda   #1              ; folder tabs
                jsr   goto_row
                ldx   #0
:f              txa
                lsr
                cmp   nfolders
                bcs   :fe
                cmp   folder
                bne   :n
                lda   #1
                sta   inverse
:n              phx
                lda   #' '
                jsr   putc
                plx
                phx
                ldy   folder_off,x
                lda   #0
                jsr   put_idx
                lda   #' '
                jsr   putc
                stz   inverse
                lda   #' '
                jsr   putc
                plx
                inx
                inx
                bra   :f
:fe             jsr   clear_eol
                lda   #2
                jsr   goto_row
                jsr   clear_eol
                jsr   draw_list
                jsr   draw_status
                jmp   draw_help

draw_list       lda   sel             ; keep the selection on screen
                cmp   top
                bcs   :below
                sta   top
:below          lda   top
                clc
                adc   #ROWS_N
                cmp   sel
                beq   :scroll
                bcs   :ok
:scroll         lda   sel
                sec
                sbc   #ROWS_N-1
                sta   top
:ok             stz   row_i
:row            lda   row_i
                clc
                adc   #ROWS_TOP
                jsr   goto_row
                lda   top
                clc
                adc   row_i
                sta   row_song
                jsr   cur_count
                cmp   row_song
                beq   :blk
                bcs   :have
:blk            jmp   :blank
:have           lda   row_song
                cmp   sel
                bne   :plain
                lda   #1
                sta   inverse
:plain          lda   #' '
                jsr   putc
                lda   row_song        ; file name, without ".SEQ"
                jsr   song_off
                tay
                ldx   #fname
                jsr   copy_pstr
                lda   fname
                and   #$FF
                cmp   #4
                bcc   :nm
                sbc   #4
                sep   #$20
                mx    %10
                sta   fname
                rep   #$20
                mx    %00
:nm             ldx   #fname
                jsr   puts
:pad1           lda   col
                cmp   #9
                bcs   :ttl
                lda   #' '
                jsr   putc
                bra   :pad1
:ttl            lda   row_song
                jsr   song_off
                clc
                adc   #20
                tay
                lda   #34
                jsr   put_idx
                lda   row_song        ; length
                jsr   song_off
                clc
                adc   #18
                tay
                lda   [idx],y
                jsr   puttime
                lda   #' '
                jsr   putc
                lda   #' '
                jsr   putc
                lda   row_song
                jsr   song_off
                clc
                adc   #16
                tay
                lda   [idx],y
                and   #1
                beq   :once
                ldx   #m_loops
                jsr   puts
:once           lda   #' '
                jsr   putc
                stz   inverse
:blank          jsr   clear_eol
                inc   row_i
                lda   row_i
                cmp   #ROWS_N
                bcs   :end
                jmp   :row
:end            rts

draw_status     lda   #ROW_STATUS
                jsr   goto_row
                stz   inverse
                lda   playing
                bne   :play
                ldx   #m_stopped
                jsr   puts
                jmp   clear_eol
:play           ldx   #m_playing
                jsr   puts
                lda   cursong
                jsr   song_off
                tay
                ldx   #fname
                jsr   copy_pstr
                ldx   #fname
                jsr   puts
                ldx   #m_bank
                jsr   puts
                ldx   #loaded_bank
                jsr   puts
                ldx   #m_close
                jsr   puts
                lda   secs
                jsr   puttime
                ldx   #m_of
                jsr   puts
                lda   cursong
                jsr   song_off
                clc
                adc   #18
                tay
                lda   [idx],y
                jsr   puttime
                jmp   clear_eol

draw_help       lda   #ROW_HELP
                jsr   goto_row
                lda   #1
                sta   inverse
                ldx   #m_help
                jsr   puts
                ldx   #m_on
                lda   loop
                bne   :p
                ldx   #m_off
:p              jsr   puts
                jsr   clear_eol
                stz   inverse
                rts

*-------------------------------------------------------------------------------
* Data.

userid          dw    0
nfolders        dw    0
folder          dw    0
sel             dw    0
top             dw    0
cursong         dw    0
playing         dw    0
seqended        dw    0
loop            dw    1
secs            dw    0
subticks        dw    0
lasttick        dw    0
lasterr         dw    0
inverse         dw    0
col             dw    0
rowbase         dw    0
row_i           dw    0
row_song        dw    0
filelen         adrl  0
lasth           adrl  0
seqh            adrl  0
folder_off      ds    MAX_FOLDERS*2
folder_cnt      ds    MAX_FOLDERS*2

* The mailbox, found by its signature (gs2-debug find_mem).
                asc   'MSPLAYMB'
mb_cmd          dw    0               ; written by the debugger
mb_arg          dw    0
mb_state        dw    0               ; 0 stopped, 1 playing, 2 loading, 3 error, $FFFF fatal
mb_folder       dw    0
mb_song         dw    0
mb_secs         dw    0
mb_error        dw    0
mb_plays        dw    0               ; sequences started (loops included)
mb_banks        dw    0               ; banks loaded

seqrec          ; SeqPlayerRec (ERS 57)
sp_buf          adrl  0
                adrl  0
                adrl  0
                adrl  0
sp_flags        dw    0
                adrl  0

o_parm          dw    2               ; OpenGS
o_ref           dw    0
o_path          adrl  0
e_parm          dw    2               ; GetEOFGS
e_ref           dw    0
e_eof           adrl  0
m_parm          dw    3               ; SetMarkGS
m_ref           dw    0
                dw    0               ; from the start
m_disp          adrl  0
r_parm          dw    4               ; ReadGS
r_ref           dw    0
r_buf           adrl  0
r_req           adrl  0
r_got           adrl  0
c_parm          dw    1               ; CloseGS
c_ref           dw    0

p_index         strl  '*:MSPLAY.IDX'
path            ds    2+64
fname           ds    32
want_bank       ds    16
loaded_bank     ds    16
wname           ds    16

linetab         dw    $400,$480,$500,$580,$600,$680,$700,$780
                dw    $428,$4A8,$528,$5A8,$628,$6A8,$728,$7A8
                dw    $450,$4D0,$550,$5D0,$650,$6D0,$750,$7D0
hexdig          asc   '0123456789ABCDEF'

m_title         str   ' MSPLAY  MIDI Synth songs'
m_fatal         str   'Start-up failed: '
m_nh            str   'memory, error $'
m_snd           str   'Sound Tools, error $'
m_load          str   'loading Tool035 (MIDI Synth), error $'
m_ms            str   'MIDI Synth, error $'
m_noidx         str   'no *:MSPLAY.IDX, error $'
m_loading       str   'Loading...'
m_eseq          str   'Sequence file'
m_ebnk          str   'Bank file'
m_ewav          str   'Wave file'
m_eplay         str   'SeqPlayer'
m_err           str   ': error $'
m_loops         str   'loops'
m_stopped       str   'Stopped.'
m_playing       str   'Playing '
m_bank          str   '  (bank '
m_close         str   ')  '
m_of            str   ' / '
m_help          str   ' Up/Down choose  Return play  Space stop  Tab folder  L loop: '
m_on            str   'on '
m_off           str   'off'

bnkbuf          ds    5632
