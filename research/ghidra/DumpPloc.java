// Decompile the functions that touch the play-location table (0x4F5040) to understand its structure
// and whether the 0x4F5040 base is shared with other (non-play-location) accesses.
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.Function;

public class DumpPloc extends GhidraScript {
    public void run() throws Exception {
        long[] addrs = {0x3FCA54L, 0x3FCC4CL, 0x431490L, 0x322F6CL, 0x4218E0L, 0x45C1B4L};
        DecompInterface di = new DecompInterface();
        di.openProgram(currentProgram);
        for (long a : addrs) {
            Function f = getFunctionContaining(toAddr(a));
            if (f == null) { println("\n==== no function @0x" + Long.toHexString(a) + " ===="); continue; }
            println("\n==== fn @0x" + Long.toHexString(f.getEntryPoint().getOffset())
                    + " (accessor 0x" + Long.toHexString(a) + ", size " + f.getBody().getNumAddresses() + ") ====");
            DecompileResults r = di.decompileFunction(f, 90, monitor);
            if (r.decompileCompleted()) println(r.getDecompiledFunction().getC());
            else println("DECOMPILE FAILED: " + r.getErrorMessage());
        }
    }
}
