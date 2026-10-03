// Decompile specific functions by address, creating them if Ghidra hasn't defined them.
import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.Function;
import ghidra.program.model.address.Address;

public class DumpFns extends GhidraScript {
    public void run() throws Exception {
        long[] starts = {0x421850L, 0x421AF0L, 0x45C140L};
        DecompInterface di = new DecompInterface();
        di.openProgram(currentProgram);
        for (long a : starts) {
            Address addr = toAddr(a);
            if (getInstructionAt(addr) == null) disassemble(addr);
            Function f = getFunctionAt(addr);
            if (f == null) f = createFunction(addr, "fn_" + Long.toHexString(a));
            println("\n==== 0x" + Long.toHexString(a) + " ====");
            if (f == null) { println("could not create function"); continue; }
            DecompileResults r = di.decompileFunction(f, 120, monitor);
            if (r.decompileCompleted()) println(r.getDecompiledFunction().getC());
            else println("DECOMPILE FAILED: " + r.getErrorMessage());
        }
    }
}
