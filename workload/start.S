/* Read argc and argv from the stack set up by gem5. */
    .section .text.start,"ax",@progbits
    .global _start
    .type _start,@function
_start:
    ld a0, 0(sp)
    addi a1, sp, 8
    andi sp, sp, -16
    call main
    li a7, 93
    ecall
1:
    j 1b
    .size _start, .-_start
    .section .note.GNU-stack,"",@progbits
