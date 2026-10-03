// Decompile the EA-Trax play-location / radio-scheduler / DJ functions to map the 0x4F5040 struct
// and decide which accessors read play-loc bytes (must relocate for >44) vs read other radio fields.
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.Function;

public class DumpRadio extends GhidraScript {
    public void run() throws Exception {
        long[] addrs = {
            0x322F50L,  // scheduler play-loc reader (lb loop, count 22)
            0x3232F0L,  // scheduler play-loc reader
            0x323430L,  // scheduler play-loc reader
            0x323070L,  // helper call-site (jal 0x21B4F0, a0=0x4F5040)
            0x421024L,  // helper call-site
            0x45C838L,  // helper call-site
            0x21B4F0L,  // helper: reads base+52
            0x21B5E0L,  // helper: reads base+61/+62
            0x3FCA34L,  // menu accessor (relocated, known play-loc) — reference
        };
        DecompInterface di = new DecompInterface();
        di.openProgram(currentProgram);
        for (long a : addrs) {
            Function f = getFunctionContaining(toAddr(a));
            if (f == null) { println("\n==== NO FUNCTION @0x" + Long.toHexString(a) + " ===="); continue; }
            println("\n==== fn @0x" + Long.toHexString(f.getEntryPoint().getOffset())
                    + "  (addr 0x" + Long.toHexString(a) + ", " + f.getBody().getNumAddresses() + " bytes) ====");
            DecompileResults r = di.decompileFunction(f, 120, monitor);
            if (r.decompileCompleted()) println(r.getDecompiledFunction().getC());
            else println("DECOMPILE FAILED: " + r.getErrorMessage());
        }
    }
}
