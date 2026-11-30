; =============================================================================
;  Arenas: loader (LZ-compressed chunks into VRAM / CGRAM), sky + parallax HDMA,
;  palette animation (NMI) and sprite weather.  Data: build/arenas.s (tools/arenas.py)
;
;  arenaTab: 16 bytes per arena
;    +0  .faraddr chunk list   (.byte kind, .word dest, .faraddr lz blob; kind 0 ends)
;          kind 1 VRAM words, 2 VRAM low bytes (Mode 7 map), 3 VRAM high bytes (Mode 7 tiles), 4 CGRAM
;    +3  .faraddr sky HDMA table (fight)   +6 .faraddr sky table (home screen)
;    +9  .faraddr params                    +12 .addr name (RODATA)   +14 pad
;  params:
;    +0  4 x (.byte rows, speed (quarters: 1, 2, 4), drift (px per 16 frames))   rows 0 ends
;    +12 .byte number of palette animations (<= 6)
;    +13 2 particle groups: .byte n, vx, vy (signed, 1/16 px per tick), frames, y0, y1, cell, sway
;    +29 sway: 16 signed bytes (x offset over the particle's phase)
;    +45 6 x (.byte cgram index, step shift, mask, 0, .word colour-list offset)
; =============================================================================

PAR_ANIMN = 12
PAR_PART  = 13
PAR_SWAY  = 29
PAR_ANIM  = 45
MAXPART   = 16
LZBUF     = $7F0000

.segment "ZEROPAGE"
lzSrc:  .res 3
lzEnd:  .res 2
lzN:    .res 2
lzOff:  .res 2
arPar:  .res 3                  ; far pointer to the current arena's params
arTmp:  .res 3

.segment "BSS"
arena:      .res 2              ; current arena
arPick:     .res 2              ; arena chosen on the select screen (versus / practice)
arFrame:    .res 2              ; NMI frame counter (palette animation, drifting bands)
parTab:     .res 16             ; HDMA ch0: BG2 h-scroll per panorama band
arBand:     .res 12             ; band table copy (rows, speed, drift)
pX:         .res MAXPART * 2    ; particles: 8.8 screen position
pY:         .res MAXPART * 2
pPh:        .res MAXPART * 2
partN:      .res 2
partCfg:    .res 16             ; copy of the two particle groups
arSway:     .res 16
pVX:        .res MAXPART * 2    ; per particle: velocity (8.8 per tick), band, tile, sway on
pVY:        .res MAXPART * 2
pY0:        .res MAXPART * 2
pY1:        .res MAXPART * 2
pTile:      .res MAXPART * 2
pSw:        .res MAXPART * 2
pFr:        .res MAXPART * 2
arSeed:     .res 2
arShowT:    .res 2              ; frames left of the arena name on the HUD (match start)
pt0:        .res 2              ; main-loop temporaries (the NMI owns ntmp*)
pt1:        .res 2
pt2:        .res 2

.segment "CODE"

; ---------------------------------------------------------------- LZ: [lzSrc] -> $7F:0000, lzEnd = length
lzDecomp:
        php
        rep     #$30
        .a16
        .i16
        ldy     #0
        lda     [lzSrc],y
        sta     lzEnd
        ldy     #2
        ldx     #0
@loop:  cpx     lzEnd
        bcs     @done
        sep     #$20
        .a8
        lda     [lzSrc],y
        iny
        cmp     #$80
        bcs     @match
        inc     a                       ; literal run of A+1 bytes
        sta     lzN
@lit:   lda     [lzSrc],y
        sta     f:LZBUF,x
        iny
        inx
        dec     lzN
        bne     @lit
        rep     #$20
        .a16
        bra     @loop
        .a8
@match: and     #$7F
        clc
        adc     #3
        rep     #$20
        .a16
        and     #$00FF
        sta     lzN
        lda     [lzSrc],y               ; distance
        iny
        iny
        sta     lzOff
        phy
        txa
        tay                             ; Y = destination
        sec
        sbc     lzOff
        tax                             ; X = source (earlier output)
        lda     lzN
        dec     a
        phb
        mvn     #^LZBUF, #^LZBUF        ; byte by byte, ascending: overlapping repeats work
        plb
        tyx
        ply
        bra     @loop
@done:  plp
        rts

; ---------------------------------------------------------------- arena record pointer -> arTmp (+0)
arenaRec:
        .a16
        lda     arena
        asl     a
        asl     a
        asl     a
        asl     a
        clc
        adc     #.loword(arenaTab)
        sta     arTmp
        sep     #$20
        .a8
        lda     #^arenaTab
        sta     arTmp+2
        rep     #$20
        .a16
        rts

; ---------------------------------------------------------------- load the current arena (display off)
loadArena:
        php
        rep     #$30
        .a16
        .i16
        lda     arena
        cmp     #NARENAS
        bcc     :+
        stz     arena
:       jsr     arenaRec
        ldy     #9                      ; params pointer
        lda     [arTmp],y
        sta     arPar
        ldy     #11
        lda     [arTmp],y
        and     #$00FF
        sep     #$20
        .a8
        sta     arPar+2
        rep     #$20
        .a16
        ldy     #0                      ; chunk list
        lda     [arTmp],y
        sta     ntmp0
        ldy     #2
        lda     [arTmp],y
        and     #$00FF
        sta     ntmp1
        ; walk the chunks: ntmp0/ntmp1 = list pointer
        lda     ntmp0
        sta     arTmp
        sep     #$20
        .a8
        lda     ntmp1
        sta     arTmp+2
        rep     #$20
        .a16
@chunk: ldy     #0
        lda     [arTmp],y
        and     #$00FF
        bne     :+
        jmp     @chunks
:       sta     ntmp2                   ; kind
        ldy     #3
        lda     [arTmp],y
        sta     lzSrc
        ldy     #5
        lda     [arTmp],y
        sep     #$20
        .a8
        sta     lzSrc+2
        rep     #$20
        .a16
        jsr     lzDecomp
        ldy     #1
        lda     [arTmp],y               ; destination
        tax
        sep     #$20
        .a8
        lda     ntmp2
        cmp     #4
        beq     @cg
        cmp     #2
        beq     @lo
        lda     #$80
        sta     VMAIN
        stx     VMADDL
        lda     ntmp2
        cmp     #3
        beq     @hi
        lda     #$01                    ; words
        sta     DMAP0
        lda     #<VMDATAL
        bra     @go
@hi:    stz     DMAP0                   ; high bytes (Mode 7 tile pixels)
        lda     #<VMDATAH
        bra     @go
@lo:    stz     VMAIN                   ; low bytes (Mode 7 map)
        stx     VMADDL
        stz     DMAP0
        lda     #<VMDATAL
        bra     @go
@cg:    txa
        sta     CGADD
        stz     DMAP0
        lda     #<CGDATA
@go:    sta     BBAD0
        ldx     #.loword(LZBUF)
        stx     A1T0L
        lda     #^LZBUF
        sta     A1B0
        ldx     lzEnd
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
        rep     #$20
        .a16
        lda     arTmp
        clc
        adc     #6
        sta     arTmp
        jmp     @chunk
@chunks:
        ; bands -> RAM
        ldy     #0
:       lda     [arPar],y
        sta     arBand,y
        iny
        iny
        cpy     #12
        bne     :-
        ; particles -> RAM, scattered over the screen
        ldy     #PAR_PART
        ldx     #0
:       lda     [arPar],y
        sta     partCfg,x
        iny
        iny
        inx
        inx
        cpx     #16
        bne     :-
        ldy     #PAR_SWAY
        ldx     #0
:       lda     [arPar],y
        sta     arSway,x
        iny
        iny
        inx
        inx
        cpx     #16
        bne     :-
        stz     partN
        lda     #0                      ; group A, then group B
        jsr     partGroup
        lda     #8
        jsr     partGroup
        plp
        rts

; A = group offset in partCfg: append its particles (a16 / i16)
partGroup:
        .a16
        sta     pt1
        tay
        lda     partCfg,y
        and     #$00FF
        bne     :+
        rts
:       sta     pt0
@p:     lda     partN
        cmp     #MAXPART
        bcc     :+
        rts
:
        asl     a
        tax
        ldy     pt1
        lda     partCfg+1,y             ; vx -> 8.8 per tick (1/16 px units)
        jsr     sx16
        sta     pVX,x
        ldy     pt1
        lda     partCfg+2,y
        jsr     sx16
        sta     pVY,x
        ldy     pt1
        lda     partCfg+3,y
        and     #$00FF
        sta     pFr,x
        lda     partCfg+4,y
        and     #$00FF
        sta     pY0,x
        lda     partCfg+5,y
        and     #$00FF
        sta     pY1,x
        lda     partCfg+6,y             ; cell -> tile (16x16 cells are 2 tiles apart)
        and     #$00FF
        asl     a
        clc
        adc     #PART_TILE | (3 << 9) | $3000
        sta     pTile,x
        lda     partCfg+7,y
        and     #$00FF
        sta     pSw,x
        jsr     arRand
        sta     pX,x
        lda     pY1,x                   ; somewhere in the band
        sec
        sbc     pY0,x
        inc     a
        sta     pt2
        jsr     arRand
        and     #$00FF
:       cmp     pt2
        bcc     :+
        sbc     pt2
        bra     :-
:       clc
        adc     pY0,x
        xba
        sta     pY,x
        jsr     arRand
        sta     pPh,x
        inc     partN
        dec     pt0
        beq     :+
        jmp     @p
:       rts

; signed byte in A (low) * 16 -> A
sx16:
        .a16
        and     #$00FF
        bit     #$0080
        beq     :+
        ora     #$FF00
:       asl     a
        asl     a
        asl     a
        asl     a
        rts

arRand:
        .a16
        lda     arSeed
        asl     a
        asl     a
        clc
        adc     arSeed
        clc
        adc     #$3619
        sta     arSeed
        eor     rng
        rts

; ---------------------------------------------------------------- HDMA: sky (ch7) and BG2 parallax (ch0)
; (called from setupHdma, a8 / i16)
arenaHdma:
        .a8
        rep     #$20
        .a16
        jsr     arenaRec
        ldy     #3                      ; fight sky
        lda     scene
        cmp     #SC_TITLE
        bne     :+
        ldy     #6                      ; home screen: sky + logo band
:       lda     [arTmp],y
        sta     A1T7L
        iny
        iny
        sep     #$20
        .a8
        lda     [arTmp],y
        sta     A1B7
        lda     #$03                    ; mode 3: CGADSUB twice, COLDATA twice
        sta     DMAP7
        lda     #$02                    ; ch0: BG2HOFS, write twice
        sta     DMAP0
        lda     #<BG2HOFS
        sta     BBAD0
        ldx     #.loword(parTab)
        stx     A1T0L
        lda     #$80
        sta     A1B0
        jsr     arenaPar
        rts

; ---------------------------------------------------------------- NMI (fight display): parallax table,
; palette animation, and ch0 back to HDMA after the frame's DMAs (a8 / i16)
arenaNmi:
        .a8
        lda     #$02
        sta     DMAP0
        lda     #<BG2HOFS
        sta     BBAD0
        ldx     #.loword(parTab)
        stx     A1T0L
        lda     #$80
        sta     A1B0
        rep     #$20
        .a16
        inc     arFrame
        sep     #$20
        .a8
        jsr     arenaPar
        ; palette animation
        rep     #$30
        .a16
        ldy     #PAR_ANIMN
        lda     [arPar],y
        and     #$00FF
        beq     @na
        sta     ntmp4
        ldy     #PAR_ANIM
@an:    sty     ntmp5
        lda     [arPar],y               ; cgram index | shift << 8
        sta     ntmp6
        iny
        iny
        lda     [arPar],y               ; mask
        and     #$00FF
        sta     ntmp7
        iny
        iny
        lda     [arPar],y               ; colour list offset
        sta     ntmp3
        lda     ntmp6
        xba
        and     #$00FF
        tax
        lda     arFrame
:       dex
        bmi     :+
        lsr     a
        bra     :-
:       and     ntmp7
        asl     a
        clc
        adc     ntmp3
        tay
        lda     [arPar],y
        tax
        sep     #$20
        .a8
        lda     ntmp6
        sta     CGADD
        txa
        sta     CGDATA
        xba
        rep     #$20
        .a16
        txa
        xba
        sep     #$20
        .a8
        sta     CGDATA
        rep     #$20
        .a16
        lda     ntmp5
        clc
        adc     #6
        tay
        dec     ntmp4
        bne     @an
@na:    sep     #$20
        .a8
        rts

; parTab from the bands: scroll = panX * speed / 4 + drift * frame / 16   (a8 entry)
arenaPar:
        .a8
        rep     #$30
        .a16
        ldx     #0                      ; band table index
        ldy     #0                      ; parTab index
@b:     lda     arBand,x
        and     #$00FF
        beq     @end
        cpx     #0
        bne     :+
        inc     a                       ; line 0 shows map row 31 (blank)
:       sep     #$20
        .a8
        sta     parTab,y
        rep     #$20
        .a16
        lda     arBand+1,x              ; speed
        and     #$00FF
        sta     ntmp0
        lda     panX
        lsr     ntmp0                   ; speed 1 -> /4, 2 -> /2, 4 -> *1
        bcc     :+
        lsr     a
        lsr     a
        bra     @sp
:       lsr     ntmp0
        bcc     @sp
        lsr     a
@sp:    sta     ntmp1
        lda     arBand+2,x              ; drift
        and     #$00FF
        beq     :+
        sta     ntmp0
        lda     arFrame
        lsr     a
        lsr     a
        lsr     a
        lsr     a
        sta     ntmp2
        lda     #0
@dm:    clc                             ; drift * (frame / 16)
        adc     ntmp2
        dec     ntmp0
        bne     @dm
        clc
        adc     ntmp1
        sta     ntmp1
:       lda     ntmp1
        and     #$01FF
        sta     parTab+1,y
        iny
        iny
        iny
        inx
        inx
        inx
        cpx     #12
        bne     @b
@end:   sep     #$20
        .a8
        lda     #1
        sta     parTab,y
        lda     #0
        sta     parTab+1,y
        sta     parTab+2,y
        sta     parTab+3,y              ; end
        rts

; ---------------------------------------------------------------- weather (60 Hz, fight display)
; particles live in screen space; leaving their band [y0, y1] brings one back in at
; the edge it moves away from (top for falling ones, bottom for rising ones), new x
partTick:
        .a16
        lda     arShowT
        beq     :+
        lda     scene                   ; (counts during fights only)
        bne     :+
        dec     arShowT
        bne     :+
        lda     #1
        sta     hudChg
:       lda     partN
        bne     :+
        rts
:       ldx     #0
@l:     lda     pX,x
        clc
        adc     pVX,x
        sta     pX,x
        inc     pPh,x
        lda     pY,x
        clc
        adc     pVY,x
        sta     pY,x
        xba
        and     #$00FF
        sta     pt0                     ; line
        lda     pY0,x
        cmp     pt0
        beq     @n
        bcs     @out                    ; above y0 (or wrapped past 0)
        lda     pY1,x
        cmp     pt0
        bcs     @n
@out:   lda     pY0,x                   ; falling: back to y0
        bit     pVY,x
        bpl     :+
        lda     pY1,x                   ; rising: back to y1
:       xba
        sta     pY,x
        jsr     arRand
        sta     pX,x
@n:     inx
        inx
        txa
        lsr     a
        cmp     partN
        bcc     @l
        rts

; OAM entries for the weather, behind the fighters (called at the end of buildOAM, a16).
; Written straight into oamBuf (small sprites, x 0..247 so the high table bits stay 0):
; the general emitSpr costs too much per sprite for 16 of them.
partOAM:
        .a16
        lda     partN
        bne     :+
        rts
:       lda     oamN
        asl     a
        asl     a
        tay                             ; Y = OAM byte offset
        ldx     #0
@l:     cpy     #512
        bcc     :+
        rts
:
        lda     pSw,x
        beq     @nosw
        lda     pPh,x                   ; sway: table over the phase (4 ticks per step)
        lsr     a
        lsr     a
        and     #$000F
        phx
        tax
        lda     arSway,x
        plx
        and     #$00FF
        bit     #$0080
        beq     @sw
        ora     #$FF00
        bra     @sw
@nosw:  lda     #0
@sw:    clc
        adc     pX+1,x                  ; pixel x = high byte (low byte of the sum kept)
        sec
        sbc     panX                    ; anchored to the view: slides when the camera turns
        and     #$00FF
        sec
        sbc     #8
        bmi     @skip                   ; (left edge: skipped rather than paying for x bit 8)
        sta     pt0
        lda     pY+1,x                  ; y - 8 in the high byte, x in the low byte
        and     #$00FF
        sec
        sbc     #8
        xba
        ora     pt0
        sta     oamBuf,y
        lda     pTile,x
        sta     pt0
        lda     pFr,x                   ; 2 frames: alternate by particle and time
        cmp     #2
        bcc     :+
        lda     pPh,x
        lsr     a
        lsr     a
        lsr     a
        sta     pt1
        txa
        lsr     a
        eor     pt1
        and     #$0001
        asl     a
        clc
        adc     pt0
        sta     pt0
:       lda     pt0
        sta     oamBuf+2,y
        iny
        iny
        iny
        iny
        inc     oamN
@skip:  inx
        inx
        txa
        lsr     a
        cmp     partN
        bcs     :+
        jmp     @l
:       rts
