#!/bin/bash
#SBATCH -A hpc2n2026-113
#SBATCH -J build-infomap
#SBATCH -w b-cn1701                 # a node with the older glibc (2.35)
#SBATCH -c 4
#SBATCH -t 00:30:00
#SBATCH -o build-%j.out
#SBATCH -e build-%j.out

#
# Usage:
#   sbatch build_infomap.sh                    # the three original versions
#   sbatch build_infomap.sh infomap_v2_16_0    # only the given source folder(s)

hostname
ldd --version | head -1             # glibc of the build node
ml purge; ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3
cd $SLURM_SUBMIT_DIR

if [ $# -eq 0 ]; then
    # Infomap 1.x / 2.0: plain make
    (cd infomap_v1_7_1 && make clean && make)
    (cd infomap_v2_0_0 && make clean && make)
    # Infomap 2.15: needs the build-native target (plain make only prints help).
    # Do NOT use NATIVE_ARCH=1: non-portable and gives 2.15.1 an unfair optimisation edge.
    (cd infomap_v2_15_1 && make clean && make build-native)
    folders="infomap_v1_7_1 infomap_v2_0_0 infomap_v2_15_1"
else
    # Newer versions: build-native when the Makefile has it (2.15+), else plain
    # make. Again without NATIVE_ARCH=1.
    for d in "$@"; do
        (cd "$d" && make clean && if make -n build-native >/dev/null 2>&1; then make build-native; else make; fi)
    done
    folders="$*"
fi

for d in $folders; do
    echo "$d needs: $(objdump -T $d/Infomap | grep -o 'GLIBC_[0-9.]*' | sort -Vu | tail -1)"
done
