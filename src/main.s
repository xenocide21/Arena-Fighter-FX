; =============================================================================
;  ARENA FIGHTER (working title) - SNES, 65816 assembly (ca65)
;  Mode 7 perspective arena + ball-jointed 3D fighters.
;
;  Screen layout (per scanline, switched by HDMA):
;    0..71   Mode 1: sky gradient (colour math), panorama (BG2), HUD (BG3), sprites
;    72..81  fog band: backdrop only + sprites
;    82..223 Mode 7: perspective floor (BG1), sprites, half-transparent shadows
;  HDMA: ch1 M7A/B, ch2 M7C/D, ch3 BG2 parallax, ch5 BGMODE, ch6 TM/TS, ch7 sky.
;  ch0 is only ever general DMA (the NMI's fighter-tile upload runs past vblank).
;
;  World units: "hu" = half floor texels.  Fighter positions are relative to the
;  arena centre (map texel 512,512).  Camera yaw a (0..255): right = (cos a, sin a),
;  forward = (sin a, -cos a) in map coordinates (x right, y down).
; =============================================================================
.p816
.smart
.include "consts.inc"
.include "fighters.inc"
.include "arenas.inc"
.include "regs.inc"

.import persp_AB0, persp_AB1, persp_AB2, persp_AB3, persp_CD0, persp_CD1, persp_CD2, persp_CD3
.import arenaTab
.import bg_pal, font2, bar2, obj_tiles
.import gsu_code, gsu_circ, sin8, cos8, recip, atan64, scale8
.import ch0_frames, ch0_anim, ch0_balls, ch0_nballs, ch0_pal, ch0_move
.import ch1_frames, ch1_anim, ch1_balls, ch1_nballs, ch1_pal, ch1_move
.import ch2_frames, ch2_anim, ch2_balls, ch2_nballs, ch2_pal, ch2_move
.import ch3_frames, ch3_anim, ch3_balls, ch3_nballs, ch3_pal, ch3_move
.import ch4_frames, ch4_anim, ch4_balls, ch4_nballs, ch4_pal, ch4_move
.import ch5_frames, ch5_anim, ch5_balls, ch5_nballs, ch5_pal, ch5_move
.import fighterNames, animLoop, ballCount, segCount
.import ch0_inputs, ch1_inputs, ch2_inputs, ch3_inputs, ch4_inputs, ch5_inputs
.import ch0_ai, ch1_ai, ch2_ai, ch3_ai, ch4_ai, ch5_ai
.import ch0_aichain, ch1_aichain, ch2_aichain, ch3_aichain, ch4_aichain, ch5_aichain
.import ch0_fin, ch1_fin, ch2_fin, ch3_fin, ch4_fin, ch5_fin
.import ch0_finName, ch1_finName, ch2_finName, ch3_finName, ch4_finName, ch5_finName
.import ch0_segs, ch1_segs, ch2_segs, ch3_segs, ch4_segs, ch5_segs
.import ch0_parts, ch1_parts, ch2_parts, ch3_parts, ch4_parts, ch5_parts
.import ch0_shapes, ch1_shapes, ch2_shapes, ch3_shapes, ch4_shapes, ch5_shapes
.export frameCount

.include "vars.inc"

.segment "CODE"
; -----------------------------------------------------------------------------
reset:
        sei
        clc
        xce
        jml     :+                  ; run from the FastROM mirror
:       rep     #$38
        .a16
        .i16
        ldx     #$1FFF
        txs
        lda     #$0000
        tcd
        sep     #$20
        .a8
        lda     #$80
        pha
        plb                         ; data bank = $80 (WRAM low, I/O, bank-0 ROM)
        lda     #$01
        sta     MEMSEL              ; FastROM
        jsr     initHardware
        jsr     spcUpload
        jsr     clearRam
        jsr     loadGraphics
        jsr     gsuInit
        rep     #$20
        jsr     loadRecords
        sep     #$20
        jsr     setupHdma
        jsr     gameInit
        lda     #$81
        sta     NMITIMEN            ; NMI + auto joypad
        lda     #$0F
        sta     INIDISP
mainLoop:
        lda     nmiFlag             ; a vblank already passed while rendering? go on
        cmp     lastNmi
        bne     :+
        jsr     waitFrame
:
        ; fixed 60 Hz game logic: run one tick per elapsed video frame (max 4)
        lda     nmiFlag
        sec
        sbc     lastNmi
        cmp     #5
        bcc     :+
        lda     #4
:       sta     tickN
        lda     nmiFlag
        sta     lastNmi
@tick:  jsr     readPads
        jsr     gameTick
        lda     dispMode
        bne     :+
        rep     #$20
        jsr     partTick
        sep     #$20
:
        dec     tickN
        bne     @tick
        lda     dispMode
        beq     :+
        rep     #$20
        jsr     menuCompose
        sep     #$20
        bra     :++
:       jsr     hudCompose
        jsr     render
:       rep     #$20
        inc     loopCount
        sep     #$20
        bra     mainLoop

waitFrame:
        lda     nmiFlag
:       cmp     nmiFlag
        beq     :-
        rts

; -----------------------------------------------------------------------------
nmi:
        rep     #$30
        pha
        phx
        phy
        phb
        phd
        sep     #$20
        lda     #$80
        pha
        plb
        lda     #$00
        xba
        lda     #$00
        rep     #$20
        tcd
        sep     #$20
        lda     RDNMI
        ldx     #0
        stx     nmiKind
        lda     dispMode
        beq     :+
        jsr     menuNmi
        jmp     @done
:       ; ---- Super FX frame upload, split over two vblanks so no VRAM write ever runs
        ; into the picture (6 KB + OAM is more than one vblank holds):
        ;   NMI 1: tiles 0..3071 -> hidden set; after the PPU work, tiles 3072.. and OAM
        ;          are copied to work RAM and the GSU is released for the next frame
        ;   NMI 2: the rest from work RAM, OAM, camera -> the new set goes on screen
        lda     palDirty            ; palette load due: the upload waits a frame
        beq     :+
        jmp     @common
:       lda     up2Pend
        beq     :+
        jmp     @half2
:       lda     upState
        bne     :+
        jmp     @common
:       lda     GSU_SFR
        and     #$20
        beq     :+
        inc     dbgBusy
        jmp     @common             ; still drawing
:       lda     #SCMR_CPU
        sta     GSU_SCMR
        lda     #$80
        sta     VMAIN
        ldx     #$6000
        lda     backSetBit+1
        sta     upSet
        beq     :+
        ldx     #$7000
:       stx     VMADDL
        ldx     #$1801
        stx     DMAP0
        ldx     #$0800
        stx     A1T0L
        lda     #$70
        sta     A1B0
        ldx     #UPHALF
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
        lda     backSetBit+1        ; frames built from now on go to the other set
        eor     #1
        sta     backSetBit+1
        ldx     m7x                 ; this frame's camera, for NMI 2
        stx     cM7x
        ldx     m7y
        stx     cM7y
        ldx     m7h
        stx     cM7h
        ldx     m7v
        stx     cM7v
        ldx     panX
        stx     cPanX
        ldx     pYaw
        stx     cYaw
        lda     #1
        sta     upCopy
        ldx     #2
        stx     nmiKind
        jmp     @common
@half2: stz     up2Pend
        ldx     #4
        stx     nmiKind
        lda     cM7x
        sta     M7X
        lda     cM7x+1
        sta     M7X
        lda     cM7y
        sta     M7Y
        lda     cM7y+1
        sta     M7Y
        lda     cM7h
        sta     M7HOFS
        lda     cM7h+1
        sta     M7HOFS
        lda     cM7v
        sta     M7VOFS
        lda     cM7v+1
        sta     M7VOFS
        ldx     cPanX
        stx     panShow             ; the panorama moves with the floor, not ahead of it
        lda     cPanX
        sta     BG2HOFS
        lda     cPanX+1
        sta     BG2HOFS
        jsr     setPerspective
        lda     #$80
        sta     VMAIN
        ldx     #$6000 + UPHALF / 2
        lda     upSet
        beq     :+
        ldx     #$7000 + UPHALF / 2
:       stx     VMADDL
        ldx     #$1801
        stx     DMAP0
        ldx     #.loword(up2Buf)
        stx     A1T0L
        lda     #^up2Buf
        sta     A1B0
        ldx     #6144 - UPHALF
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
        stz     OAMADDL
        stz     OAMADDH
        ldx     #$0400
        stx     DMAP0               ; mode 0 -> $2104
        ldx     #.loword(oamShad)
        stx     A1T0L
        lda     #^oamShad
        sta     A1B0
        ldx     #544
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
        inc     dbgUp
@common:
        ; fighter palettes (after a character change)
        lda     palDirty
        beq     :+
        stz     palDirty
        ldx     #6
        stx     nmiKind
        jsr     loadFighterPalettes
:       ; HUD rows (BG3 map rows 1..4) if changed
        lda     hudDirty
        beq     @skip
        stz     hudDirty
        lda     #$80
        sta     VMAIN
        ldx     #$5820              ; BG3 map row 1
        stx     VMADDL
        ldx     #$1801
        stx     DMAP0
        ldx     #hudBuf
        stx     A1T0L
        lda     #$80
        sta     A1B0
        ldx     #160*2
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
@skip:  ; home-screen logo band (BG3 rows 22..26)
        lda     bandDirty
        beq     :+
        stz     bandDirty
        lda     #$80
        sta     VMAIN
        ldx     #$5800 + 22 * 32
        stx     VMADDL
        ldx     #$1801
        stx     DMAP0
        ldx     #.loword(bandBuf)
        stx     A1T0L
        lda     #^bandBuf
        sta     A1B0
        ldx     #5 * 32 * 2
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
:       jsr     arenaNmi            ; parallax table, palette animation, ch0 back to HDMA
        lda     #$0F
        sec
        sbc     dimLvl
        sta     INIDISP
        jsr     nmiLines
        lda     upCopy              ; after all PPU writes: may run into the picture
        beq     @done
        stz     upCopy
        jsr     upToWram
@done:
        inc     nmiFlag
        rep     #$30
        pld
        plb
        ply
        plx
        pla
        rti

irq:
        rti

UPHALF = 3072
; NMI 1 tail: GSU RAM tiles UPHALF.. -> up2Buf (DMA via WMDATA), oamBuf -> oamShad,
; then the GSU is free to draw the next frame
upToWram:
        .a8
        .i16
        ldx     #.loword(up2Buf)
        stx     $2181               ; WMADDL/M
        lda     #^up2Buf
        sta     $2183
        ldx     #$8000              ; A -> B, fixed B address
        stx     DMAP0               ; DMAP0 = 0, BBAD0 = $80 ($2180 WMDATA)
        ldx     #$0800 + UPHALF
        stx     A1T0L
        lda     #$70
        sta     A1B0
        ldx     #6144 - UPHALF
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
        rep     #$30
        .a16
        phb
        lda     #544 - 1
        ldx     #.loword(oamBuf)
        ldy     #.loword(oamShad)
        mvn     #$7E, #^oamShad
        plb
        sep     #$20
        .a8
        lda     #1
        sta     up2Pend
        stz     upState             ; the GSU may start the next frame
        rts

; debug: dbgVmax = most scanlines any fight NMI has taken (vblank is 37; more = into the picture)
nmiLines:
        .a8
        lda     $213F               ; reset the OPVCT read flip-flop
        lda     $2137               ; latch H/V counters
        lda     $213D
        xba
        lda     $213D
        and     #$01
        xba
        rep     #$20
        .a16
        cmp     #225
        bcs     :+
        adc     #262
:       sec
        sbc     #225
        ldx     nmiKind
        cmp     dbgVmax,x
        bcc     :+
        sta     dbgVmax,x
:       sep     #$20
        .a8
        rts

; -----------------------------------------------------------------------------
; HDMA source for M7A..D: table of the current yaw (angles >= 128 live in the next bank)
setPerspective:
        ; tables for the current yaw: 64 angles per bank, PERSP_TAB_SIZE bytes each
        rep     #$30
        .a16
        .i16
        phx
        lda     cYaw
        and     #$003F
        asl     a
        tax
        lda     f:perspOff,x
        sta     ntmp1               ; offset within the bank
        lda     cYaw
        and     #$00C0
        lsr     a
        lsr     a
        lsr     a
        lsr     a
        lsr     a                   ; quarter * 2
        tax
        lda     f:perspAB,x
        clc
        adc     ntmp1
        sta     A1T1L
        lda     f:perspCD,x
        clc
        adc     ntmp1
        sta     A1T2L
        txa
        lsr     a
        tax
        sep     #$20
        .a8
        lda     f:perspABb,x
        sta     A1B1
        lda     f:perspCDb,x
        sta     A1B2
        plx
        rts
perspOff:
.repeat 64, I
        .word   I * PERSP_TAB_SIZE
.endrep
perspAB:  .word .loword(persp_AB0), .loword(persp_AB1), .loword(persp_AB2), .loword(persp_AB3)
perspCD:  .word .loword(persp_CD0), .loword(persp_CD1), .loword(persp_CD2), .loword(persp_CD3)
perspABb: .byte ^persp_AB0, ^persp_AB1, ^persp_AB2, ^persp_AB3
perspCDb: .byte ^persp_CD0, ^persp_CD1, ^persp_CD2, ^persp_CD3

; -----------------------------------------------------------------------------
initHardware:
        lda     #$80
        sta     INIDISP
        stz     NMITIMEN
        ldx     #$2101              ; clear PPU registers $2101-$2133
:       stz     $00,x
        inx
        cpx     #$2134
        bne     :-
        lda     #$80
        sta     INIDISP
        stz     NMITIMEN
        stz     HDMAEN
        rts

clearRam:
        rep     #$20
        .a16
        ldx     #$0000
:       stz     $0000,x
        inx
        inx
        cpx     #$1E00
        bne     :-
        sep     #$20
        .a8
        rts

; DMA helper: A1 (24-bit source) in tmp24, size in X, dest VRAM word address in Y, mode word writes
.macro VRAM_DMA src, dst, size
        ldx     #dst
        stx     VMADDL
        ldx     #$1801
        stx     DMAP0
        ldx     #.loword(src)
        stx     A1T0L
        lda     #^src
        sta     A1B0
        ldx     #size
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
.endmacro

loadGraphics:
        lda     #$80
        sta     VMAIN               ; increment after high byte
        VRAM_DMA font2, $5000, 64*16
        VRAM_DMA bar2, $5200, 9*16
        VRAM_DMA logo2, $5000 + LOGO_T0 * 8, LOGO_NT * 16
        VRAM_DMA obj_tiles, $6000, $4000
        ; clear BG3 map ($5800, 32x32)
        ldx     #$5800
        stx     VMADDL
        ldx     #1024
:       stz     VMDATAL
        stz     VMDATAH
        dex
        bne     :-
        ; palettes: BG 0..127
        stz     CGADD
        ldx     #$2200
        stx     DMAP0
        ldx     #.loword(bg_pal)
        stx     A1T0L
        lda     #^bg_pal
        sta     A1B0
        ldx     #256
        stx     DAS0L
        lda     #$01
        sta     MDMAEN
        ; the arena: Mode 7 floor, BG2 panorama, BG palettes 1-7, particle tiles + OBJ palette 5
        jsr     loadArena
        sep     #$20
        .a8
        ; OBJ palette 7: shadow (black, drawn with half colour math)
        lda     #$F0
        sta     CGADD
        stz     CGDATA
        stz     CGDATA
        lda     #$00
        stz     CGDATA
        stz     CGDATA
        ; OBJ palette 6: hit sparks (white/yellow/orange)
        lda     #$E0
        sta     CGADD
        ldx     #0
:       lda     sparkPal,x
        sta     CGDATA
        inx
        cpx     #8
        bne     :-
        ; video registers
        lda     #$09
        sta     BGMODE
        lda     #$49                ; BG2 map $4800, 64x32
        sta     BG2SC
        lda     #$58                ; BG3 map $5800
        sta     BG3SC
        lda     #$40                ; BG2 tiles $4000
        sta     BG12NBA
        lda     #$05                ; BG3 tiles $5000
        sta     BG34NBA
        lda     #$63                ; OBJ 16x16/32x32, base $6000
        sta     OBSEL
        lda     #$C0                ; Mode 7: outside the map -> tile 0 (water)
        sta     M7SEL
        lda     #$02                ; colour math source: sub screen (fixed colour as its backdrop)
        sta     CGWSEL
        lda     #$40|$08            ; fixed colour green component (sky)
        sta     COLDATA
        lda     #$FF                ; BG3 v-scroll: row 0 at line 1
        sta     BG3VOFS
        stz     BG3VOFS
        lda     #$FF
        sta     BG2VOFS
        stz     BG2VOFS
        rts

sparkPal: .word $0000, $7FFF, $3BFF, $11FF

; -----------------------------------------------------------------------------
; HDMA: ch1-4 Mode 7 matrix (perspective), ch5 BGMODE, ch6 TM/TS, ch7 CGADSUB/COLDATA (sky)
setupHdma:
        lda     #$03                ; mode 3: M7A, M7A, M7B, M7B (ch1) / M7C, M7C, M7D, M7D (ch2)
        sta     DMAP1
        sta     DMAP2
        lda     #<M7A
        sta     BBAD1
        lda     #<M7C
        sta     BBAD2
        stz     DMAP5               ; mode 0
        lda     #<BGMODE
        sta     BBAD5
        ldx     #.loword(hdmaMode)
        lda     scene
        cmp     #SC_TITLE
        bne     :+
        ldx     #.loword(hdmaModeT)
:       stx     A1T5L
        lda     #^hdmaMode
        sta     A1B5
        lda     #$01                ; mode 1: two registers
        sta     DMAP6
        lda     #<TM
        sta     BBAD6
        ldx     #.loword(hdmaLayers)
        lda     scene
        cmp     #SC_TITLE
        bne     :+
        ldx     #.loword(hdmaLayersT)
:       stx     A1T6L
        lda     #^hdmaLayers
        sta     A1B6
        lda     #<CGADSUB
        sta     BBAD7
        jsr     arenaHdma               ; ch7 sky of this arena, ch3 BG2 parallax
        rep     #$20
        lda     pYaw
        sta     cYaw
        lda     panX
        sta     panShow
        sep     #$20
        jsr     setPerspective
        lda     #%11101110              ; ch0 stays free for the NMI's DMA (HDMA on a channel
        sta     HDMAEN                  ; mid-DMA would cut the fighter-tile upload short)
        rts

hdmaMode:   .byte FLOOR0, $09, 1, $07, 0
hdmaLayers: .byte HORIZON, $16, $00, FOG, $10, $00, 1, $11, $01, 0
; home screen: the bottom 48 lines go back to Mode 1 for the logo band (BG3 + sprites)
BAND = 176
hdmaModeT:   .byte FLOOR0, $09, BAND - FLOOR0, $07, 1, $09, 0
hdmaLayersT: .byte HORIZON, $16, $00, FOG, $10, $00, BAND - FLOOR0, $11, $01, 1, $14, $00, 0

.include "math.s"
.include "render.s"
.include "game.s"
.include "sound.s"
.include "menu.s"
.include "arena.s"

; -----------------------------------------------------------------------------
.segment "HEADER"
        .byte   "ARENA FIGHTER        "  ; 21 bytes
        .byte   $30                 ; LoROM + FastROM
        .byte   $15                 ; Super FX (GSU-2) + RAM + battery
        .byte   $0B                 ; 2 MB (the second megabyte holds the arenas)
        .byte   $06                 ; 64 KB battery-backed Game Pak RAM (records at $70:F000)
        .byte   $01
        .byte   $33
        .byte   $02                 ; version 1.2 (mask ROM revision; see CHANGELOG.md)
        .word   $FFFF, $0000
.segment "VECTORS"
        .word   0, 0, 0, 0, 0, .loword(nmi), 0, .loword(irq)
        .word   0, 0, 0, 0, 0, 0, .loword(reset), 0
