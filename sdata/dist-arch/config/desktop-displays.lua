hl.monitor({
    output = "desc:LG Electronics LG ULTRAGEAR 605BNBJ0Y677",
    mode = "preferred",
    position = "0x0",
    scale = 1
})

hl.monitor({
    output = "desc:GIGA-BYTE TECHNOLOGY CO. LTD. G27QC A 0x000000A3",
    mode = "preferred",
    position = "2560x0",
    scale = 1
})

-- Pointer movement can wake both displays immediately after clicking Screen Off.
hl.config({
    misc = {
        mouse_move_enables_dpms = false,
        key_press_enables_dpms = true
    }
})
