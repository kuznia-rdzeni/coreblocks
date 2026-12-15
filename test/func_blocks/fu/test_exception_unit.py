from types import MappingProxyType

from coreblocks.func_blocks.fu.exception import ExceptionUnitFn, ExceptionUnitComponent
from coreblocks.arch import ExceptionCause, Funct3
from coreblocks.arch import OpType

from coreblocks.interface.layouts import FetchLayouts
from test.func_blocks.fu.functional_common import ExecFn, FunctionalUnitTestCase


class TestExceptionUnit(FunctionalUnitTestCase[ExceptionUnitFn.Fn]):
    func_unit = ExceptionUnitComponent()
    number_of_tests = 1
    zero_imm = False

    ops = MappingProxyType(
        {
            ExceptionUnitFn.Fn.EBREAK: ExecFn(OpType.EBREAK),
            ExceptionUnitFn.Fn.ECALL: ExecFn(OpType.ECALL),
            ExceptionUnitFn.Fn.INSTR_ACCESS_FAULT: ExecFn(OpType.EXCEPTION, Funct3._EINSTRACCESSFAULT),
            ExceptionUnitFn.Fn.ILLEGAL_INSTRUCTION: ExecFn(OpType.EXCEPTION, Funct3._EILLEGALINSTR),
            ExceptionUnitFn.Fn.BREAKPOINT: ExecFn(OpType.EXCEPTION, Funct3._EBREAKPOINT),
            ExceptionUnitFn.Fn.INSTR_PAGE_FAULT: ExecFn(OpType.EXCEPTION, Funct3._EINSTRPAGEFAULT),
        }
    )

    @staticmethod
    def compute_result(i1: int, i2: int, i_imm: int, pc: int, fn: ExceptionUnitFn.Fn, xlen: int) -> dict[str, int]:
        cause = None
        mtval = 0

        at_second_half = (i_imm & FetchLayouts.FaultFlag.EXCEPTION_ON_SECOND_HALF) != 0

        match fn:
            case ExceptionUnitFn.Fn.EBREAK | ExceptionUnitFn.Fn.BREAKPOINT:
                cause = ExceptionCause.BREAKPOINT
                mtval = pc
            case ExceptionUnitFn.Fn.ECALL:
                cause = ExceptionCause.ENVIRONMENT_CALL_FROM_M
            case ExceptionUnitFn.Fn.INSTR_ACCESS_FAULT:
                cause = ExceptionCause.INSTRUCTION_ACCESS_FAULT
                mtval = pc + (2 if at_second_half else 0)
            case ExceptionUnitFn.Fn.INSTR_PAGE_FAULT:
                cause = ExceptionCause.INSTRUCTION_PAGE_FAULT
                mtval = pc + (2 if at_second_half else 0)
            case ExceptionUnitFn.Fn.ILLEGAL_INSTRUCTION:
                cause = ExceptionCause.ILLEGAL_INSTRUCTION
                mtval = i_imm  # in case of illegal instruction, raw instr bits are passed in imm field

        return {"result": 0} | {"exception": cause, "mtval": mtval} if cause is not None else {}

    def test_fu(self):
        self.run_standard_fu_test()
