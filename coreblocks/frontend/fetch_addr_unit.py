from amaranth import *
from transactron import *
from transactron.utils import logging, mux

from coreblocks.params import GenParams
from coreblocks.interface.layouts import BranchPredictionLayouts

log = logging.HardwareLogger("frontend.fau")


class FetchAddressUnit(Elaboratable):
    """
    Holds the next fetch PC and the BPU's opaque context that goes with it. A redirect
    from the FTQ takes priority over a BPU correction, which in turn takes priority over
    the BPU's initial prediction.
    """

    write: Provided[Method]
    """Supply the next fetch PC, replacing any stored prediction. Forwarded to a `read` in the same cycle."""
    bpu_redirect: Provided[Method]
    """
    Replace the next fetch PC with a BPU correction.
    """
    read: Provided[Method]
    """Consume the current fetch PC. Blocks until a valid PC is available."""
    redirect: Provided[Method]
    """Replace the next address with the FTQ's winning redirect or invalidate it on a stall."""

    def __init__(self, gen_params: GenParams):
        self.gen_params = gen_params

        layouts = self.gen_params.get(BranchPredictionLayouts)

        self.write = Method(i=layouts.fetch_address)
        self.bpu_redirect = Method(i=layouts.fetch_address)
        self.read = Method(o=layouts.fetch_address)
        self.redirect = Method(i=layouts.fetch_address_redirect)

    def elaborate(self, platform):
        m = TModule()

        address = Signal(self.read.data_out.shape(), init={"pc": self.gen_params.start_pc})
        valid = Signal(init=1)

        self.write.schedule_before(self.read)  # to avoid combinational loops

        # Each prediction request consumes the current PC, leaving room for the result.
        @def_method(m, self.write)
        def _(arg):
            log.assertion(m, ~valid, "BPU target would overwrite an unconsumed fetch PC")
            m.d.sync += address.eq(arg)

        @def_method(m, self.read, ready=valid | self.write.run)
        def _():
            return mux(self.write.run, self.write.data_in, address)

        m.d.sync += valid.eq((valid | self.write.run) & ~self.read.run)

        @def_method(m, self.bpu_redirect)
        def _(arg):
            log.assertion(m, ~self.read.run, "BPU redirect must not coincide with a fetch PC read")
            m.d.sync += [address.eq(arg), valid.eq(1)]

        @def_method(m, self.redirect)
        def _(pc, context, pc_valid):
            m.d.sync += [address.pc.eq(pc), address.context.eq(context), valid.eq(pc_valid)]

        return m
