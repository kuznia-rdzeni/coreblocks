from amaranth import *
from transactron import TModule, Method, def_method, Transaction
from transactron.utils.transactron_helpers import from_method_layout
from coreblocks.func_blocks.fu.fpu.fpu_common import (
    RoundingModes,
    FPUParams,
    create_data_input_layout,
    create_output_layout,
    FPUCommonValues,
)
from coreblocks.func_blocks.fu.fpu.fpu_error_module import FPUErrorModule
from coreblocks.func_blocks.fu.fpu.fpu_rounding_module import FPURounding
from coreblocks.func_blocks.fu.fpu.dr_division import DrDivParams, DrDivModule
from coreblocks.func_blocks.fu.fpu.qsf_tables import R4A2RED_PARAMS
from coreblocks.func_blocks.fu.fpu.otfc import DigitWidth
from transactron.utils.amaranth_ext import count_leading_zeros


class FPUDivMethodLayout:
    """FPU division module method layout
    v

        Parameters
        ----------
        fpu_params; FPUParams
            FPU parameters
    """

    def __init__(self, *, fpu_params: FPUParams):
        self.div_in_layout = [
            ("op_1", create_data_input_layout(fpu_params)),
            ("op_2", create_data_input_layout(fpu_params)),
            ("rounding_mode", RoundingModes),
        ]
        """
        | Input layout for multiplication
        | op_1 - layout containing data of the first operand
        | op_2 - layout containing data of the second operand
        | rounding_mode - selected rounding mode
        | op_1 and op_2 are created using
          :meth:`create_data_input_layout <coreblocks.func_blocks.fu.fpu.fpu_common.create_data_input_layout>`
        """
        self.div_out_layout = create_output_layout(fpu_params)
        """
        Output layout for division. Created using
        :meth:`create_output_layout <coreblocks.func_blocks.fu.fpu.fpu_common.create_output_layout>`
        """


class FPUDivModule(Elaboratable):
    """
    | FPU division top module
    | The floating point division consists of two parts:
    | 1. Exponent calcuation - turning both exponents from biased form into un-biased form
    | and then subtracting them together and turing result back into biased form
    | 2. Significand multiplication - Fixed point divison. Important part is that
    | for SRT the operands the divisor need to be in range 1/2 <= d < 1.
    | We deal with with subnormal number by extending exponents range and turning subnormal
    | numbers into normalised numbers.

    Parameters
    ----------
    fpu_params: FPUParams
        FPU rounding module parameters

    Attributes
    ----------
    div_request: Method
        Transactional method for initiating division.
        Takes
        :meth:`div_in_layout <coreblocks.func_blocks.fu.fpu.fpu_div.FPUDivMethodLayout.div_in_layout>`
        as argument.
    div_response: Method
        Transactional method for returning result of division.
        Returns result as
        :meth:`div_out_layout <coreblocks.func_blocks.fu.fpu.fpu_div.FPUDivMethodLayout.div_out_layout>`.
    """

    def __init__(self, *, fpu_params: FPUParams):
        self.fpu_params = fpu_params
        self.method_layouts = FPUDivMethodLayout(fpu_params=self.fpu_params)
        self.common_values = FPUCommonValues(self.fpu_params)
        self.div_request = Method(
            i=self.method_layouts.div_in_layout,
        )
        self.div_result = Method(o=self.method_layouts.div_out_layout)
        # +2 for guard and round bit and +2 due to init condition
        self.dr_div_result_length = self.fpu_params.sig_width + 4
        assert self.dr_div_result_length % 2 == 0
        self.qsf_params = R4A2RED_PARAMS
        self.div_params = DrDivParams(
            iterations=self.dr_div_result_length // 2,
            fractional_bits=self.fpu_params.sig_width,
            result_fractional_bits=self.dr_div_result_length,
            digit_w=DigitWidth.WIDTH_TWO,
        )

    def elaborate(self, platform):
        m = TModule()

        m.submodules.rounding_module = rounding_module = FPURounding(fpu_params=self.fpu_params)
        m.submodules.exception_module = exception_module = FPUErrorModule(fpu_params=self.fpu_params)
        m.submodules.srt_division = srt_division = DrDivModule(div_params=self.div_params, qsf_params=self.qsf_params)

        rounding_response = Signal(from_method_layout(rounding_module.method_layouts.rounding_out_layout))
        exception_response = Signal(from_method_layout(exception_module.method_layouts.error_out_layout))

        bias = self.common_values.bias
        min_real_exp = Const(1 - bias)
        max_real_exp = Const(self.common_values.max_exp - bias)
        pre_op_norm_exp_min = 2 * min_real_exp.value
        pre_op_norm_exp_max = 2 * max_real_exp.value + 2

        saved_op1 = Signal(from_method_layout(create_data_input_layout(self.fpu_params)))
        saved_op2 = Signal(from_method_layout(create_data_input_layout(self.fpu_params)))
        saved_rm = Signal(RoundingModes)
        pre_op_norm_exp = Signal(range(pre_op_norm_exp_min, pre_op_norm_exp_max + 1))
        op_1_norm_shift = Signal(range(0, self.fpu_params.sig_width + 1))
        op_2_norm_shift = Signal(range(0, self.fpu_params.sig_width + 1))
        final_sign = Signal()
        srt_response = Signal(from_method_layout(srt_division.method_layouts.division_run_out_layout))

        with m.FSM(init="IDLE"):
            with m.State("IDLE"):

                @def_method(m, self.div_request)
                def _(op_1, op_2, rounding_mode):
                    m.d.sync += saved_op1.eq(op_1)
                    m.d.sync += saved_op2.eq(op_2)
                    m.d.sync += saved_rm.eq(rounding_mode)
                    m.d.sync += final_sign.eq(op_1.sign ^ op_2.sign)
                    op_1_subn = ~op_1.sig[-1]
                    op_2_subn = ~op_2.sig[-1]

                    # exponent before potential operand normalization
                    sum_of_exp = op_1.exp - op_2.exp
                    # Because exp = 0 and exp = 1 represent the same exponent emin,
                    # to properly calcuate pre_op_norm_exp we have to adjust those exponents
                    # in case they are 0 and represent subnormal number
                    subn_correction = op_1_subn - op_2_subn
                    m.d.sync += pre_op_norm_exp.eq(sum_of_exp + subn_correction)

                    # One of the ways to deal with subnormal values is to normalise them,
                    # record additional shifts in exponent and adjust for this during normalization
                    m.d.sync += op_1_norm_shift.eq(count_leading_zeros(op_1.sig))
                    m.d.sync += op_2_norm_shift.eq(count_leading_zeros(op_2.sig))

                    norm_op_1_sig = Signal(self.fpu_params.sig_width)
                    norm_op_2_sig = Signal(self.fpu_params.sig_width)

                    m.d.av_comb += norm_op_1_sig.eq(op_1.sig << count_leading_zeros(op_1.sig))
                    m.d.av_comb += norm_op_2_sig.eq(op_2.sig << count_leading_zeros(op_2.sig))

                    with Transaction().body(m):
                        srt_division.div_init(m, d=norm_op_2_sig, x=norm_op_1_sig)
                        m.next = "WAIT"

            with m.State("WAIT"):
                with Transaction().body(m):
                    m.d.sync += srt_response.eq(srt_division.div_result(m))
                    m.next = "FINISH"
            with m.State("FINISH"):
                quotient = Signal(self.fpu_params.sig_width)
                round_bit = Signal()
                sticky_bit_parts = Signal(2)
                # [-1] is 2^1 [-2] is 2^0 for our parameters
                with m.If(~srt_response["result"][-2]):
                    m.d.av_comb += Cat(sticky_bit_parts, Cat(round_bit, quotient)).eq(srt_response["result"] << 1)
                with m.Else():
                    m.d.av_comb += Cat(sticky_bit_parts, Cat(round_bit, quotient)).eq(srt_response["result"])
                # m.d.av_comb += Print(Format("quotient: {:024b}", quotient))
                # m.d.av_comb += Print(Format("SRT: {:028b}", srt_response["result"]))
                # m.d.av_comb += Print(Format("zero_rem: {}", srt_response["zero_rem"]))
                # m.d.av_comb += Print(Format("SRT[2]: {}", srt_response["result"][-2]))
                post_div_exp_min = pre_op_norm_exp_min - (2 * self.fpu_params.sig_width)
                post_div_exp_max = pre_op_norm_exp_max + 1
                post_div_exp = Signal(range(post_div_exp_min, post_div_exp_max + 1))
                m.d.av_comb += post_div_exp.eq(
                    pre_op_norm_exp - op_1_norm_shift + op_2_norm_shift - ~srt_response["result"][-2]
                )

                div_exp = Signal(self.fpu_params.exp_width)
                div_sig = Signal(self.fpu_params.sig_width)
                round_bit_rm = Signal()
                sticky_bit_rm = Signal()
                with m.If(post_div_exp >= min_real_exp):
                    m.d.av_comb += div_exp.eq(
                        Mux(
                            post_div_exp >= max_real_exp,
                            self.common_values.max_exp,
                            post_div_exp + bias,
                        )
                    )
                    m.d.av_comb += div_sig.eq(quotient)
                    m.d.av_comb += round_bit_rm.eq(round_bit)
                    m.d.av_comb += sticky_bit_rm.eq(sticky_bit_parts | ~srt_response["zero_rem"])
                with m.Elif(post_div_exp < min_real_exp):
                    # In this case value always will be subnormal
                    m.d.av_comb += div_exp.eq(0)
                    shift_needed = Signal(unsigned(self.fpu_params.exp_width))
                    shift = min_real_exp - post_div_exp
                    width_of_sig = self.fpu_params.sig_width + 1
                    m.d.av_comb += shift_needed.eq(Mux(shift > width_of_sig, width_of_sig, shift))
                    reconstruced_sig = Signal(width_of_sig * 2)
                    m.d.av_comb += reconstruced_sig.eq(Cat(round_bit, quotient) << width_of_sig)
                    extended_shifted_sig = Signal(width_of_sig * 2)
                    m.d.av_comb += extended_shifted_sig.eq(reconstruced_sig >> shift_needed)
                    shifted_out_bits = Signal(width_of_sig)
                    m.d.av_comb += Cat(shifted_out_bits, Cat(round_bit_rm, div_sig)).eq(extended_shifted_sig)
                    m.d.av_comb += sticky_bit_rm.eq(
                        shifted_out_bits.any() | sticky_bit_parts | ~srt_response["zero_rem"]
                    )

                with Transaction().body(m):
                    resp = rounding_module.rounding_request(
                        m,
                        sign=final_sign,
                        sig=div_sig,
                        exp=div_exp,
                        round_bit=round_bit_rm,
                        sticky_bit=sticky_bit_rm,
                        rounding_mode=saved_rm,
                    )
                    m.d.av_comb += rounding_response.eq(resp)

                is_inf = Signal()
                m.d.av_comb += is_inf.eq(saved_op1.is_inf | saved_op2.is_inf)
                bad_inf = Signal()
                m.d.av_comb += bad_inf.eq(saved_op1.is_inf & saved_op2.is_inf)
                is_zero = Signal()
                m.d.av_comb += is_zero.eq(saved_op1.is_zero | saved_op2.is_zero)
                zero_by_zero = Signal()
                m.d.av_comb += zero_by_zero.eq(saved_op1.is_zero & saved_op2.is_zero)
                div_by_zero = Signal()
                m.d.av_comb += div_by_zero.eq(~zero_by_zero & saved_op2.is_zero)
                is_nan = Signal()
                m.d.av_comb += is_nan.eq(saved_op1.is_nan | saved_op2.is_nan | bad_inf)

                exc_sig = Signal(self.fpu_params.sig_width)
                exc_exp = Signal(self.fpu_params.exp_width)
                exc_sign = Signal()
                inexact = Signal()
                invalid_operation = Signal()

                with m.If(is_nan | is_inf | is_zero):
                    m.d.av_comb += inexact.eq(0)
                    with m.If(is_nan):
                        is_any_snan = ((~saved_op1.sig[-2]) & saved_op1.is_nan) | (
                            (~saved_op2.sig[-2]) & saved_op2.is_nan
                        )
                        m.d.av_comb += exc_sign.eq(0)
                        m.d.av_comb += exc_exp.eq(self.common_values.max_exp)
                        m.d.av_comb += exc_sig.eq(self.common_values.canonical_nan_sig)
                        m.d.av_comb += invalid_operation.eq(is_any_snan | bad_inf)
                    with m.Elif(is_inf & ~(bad_inf)):
                        m.d.av_comb += exc_sign.eq(final_sign)
                        m.d.av_comb += exc_exp.eq(Mux(saved_op1.is_inf, saved_op1.exp, saved_op2.exp))
                        m.d.av_comb += exc_sig.eq(Mux(saved_op1.is_inf, saved_op1.sig, saved_op2.sig))
                    with m.Elif(is_zero):
                        with m.If(zero_by_zero):
                            m.d.av_comb += exc_sign.eq(0)
                            m.d.av_comb += exc_exp.eq(self.common_values.max_exp)
                            m.d.av_comb += exc_sig.eq(self.common_values.canonical_nan_sig)
                            m.d.av_comb += invalid_operation.eq(1)
                        with m.Elif(div_by_zero):
                            m.d.av_comb += exc_sign.eq(final_sign)
                            m.d.av_comb += exc_exp.eq(self.common_values.max_exp)
                            m.d.av_comb += exc_sig.eq(2 ** (self.fpu_params.sig_width - 1))
                        with m.Else():
                            m.d.av_comb += exc_sign.eq(final_sign)
                            m.d.av_comb += exc_exp.eq(0)
                            m.d.av_comb += exc_sig.eq(0)
                with m.Else():
                    m.d.av_comb += exc_sign.eq(final_sign)
                    m.d.av_comb += exc_exp.eq(rounding_response["exp"])
                    m.d.av_comb += inexact.eq(rounding_response["inexact"])
                    with m.If(rounding_response["exp"] == self.common_values.max_exp):
                        m.d.av_comb += exc_sig.eq(2 ** (self.fpu_params.sig_width - 1))
                    with m.Else():
                        m.d.av_comb += exc_sig.eq(rounding_response["sig"])

                with Transaction().body(m):
                    resp = exception_module.error_checking_request(
                        m,
                        sign=exc_sign,
                        sig=exc_sig,
                        exp=exc_exp,
                        rounding_mode=saved_rm,
                        inexact=inexact,
                        invalid_operation=invalid_operation,
                        division_by_zero=div_by_zero,
                        input_inf=is_inf,
                    )
                    m.d.sync += exception_response.eq(resp)
                    m.next = "RESULT"

            with m.State("RESULT"):

                @def_method(m, self.div_result)
                def _():
                    m.next = "IDLE"
                    return exception_response

        return m
