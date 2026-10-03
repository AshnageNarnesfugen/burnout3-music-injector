// Decompile the functions containing a list of addresses. Addresses come from the B3_ADDRS
// environment variable (comma-separated hex), so one script serves every investigation.
//   B3_ADDRS=431460,431524 analyzeHeadless ~/b3_ghidra B3proj -process SLUS_210.50.elf \
//       -noanalysis -scriptPath research/ghidra -postScript DumpAt.java
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.Function;
import java.util.*;

public class DumpAt extends GhidraScript {
    public void run() throws Exception {
        String env = System.getenv("B3_ADDRS");
        if (env == null || env.isEmpty()) {
            println("set B3_ADDRS=comma,separated,hex");
            return;
        }
        DecompInterface di = new DecompInterface();
        di.openProgram(currentProgram);
        Set<String> seen = new HashSet<>();
        for (String tok : env.split(",")) {
            long a = Long.parseLong(tok.trim().replace("0x", ""), 16);
            Function f = getFunctionContaining(toAddr(a));
            if (f == null) {
                println("\n==== NO FUNCTION @0x" + Long.toHexString(a) + " ====");
                continue;
            }
            String key = f.getEntryPoint().toString();
            if (!seen.add(key)) {
                println("\n==== (0x" + Long.toHexString(a) + " is inside "
                        + f.getName() + " @" + key + ", already printed) ====");
                continue;
            }
            println("\n==== fn " + f.getName() + " @0x" + key
                    + "  (asked for 0x" + Long.toHexString(a) + ") ====");
            DecompileResults r = di.decompileFunction(f, 120, monitor);
            if (r != null && r.decompileCompleted()) {
                println(r.getDecompiledFunction().getC());
            } else {
                println("DECOMPILE FAILED: " + (r == null ? "null" : r.getErrorMessage()));
            }
        }
        di.dispose();
    }
}
