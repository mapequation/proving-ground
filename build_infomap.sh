#!/bin/bash
#SBATCH -A hpc2n2026-113
#SBATCH -J build-infomap
#SBATCH -w b-cn1701                 # a node with the older glibc (2.35)
#SBATCH -c 4
#SBATCH -t 00:30:00
#SBATCH -o build-%j.out
#SBATCH -e build-%j.out

hostname
ldd --version | head -1             # glibc of the build node
ml purge; ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3
cd $SLURM_SUBMIT_DIR

# Infomap 1.x / 2.0: plain make
(cd infomap_v1_7_1 && make clean && make)
(cd infomap_v2_0_0 && make clean && make)
# Infomap 2.15: needs the build-native target (plain make only prints help).
# Do NOT use NATIVE_ARCH=1: non-portable and gives 2.15.1 an unfair optimisation edge.
(cd infomap_v2_15_1 && make clean && make build-native)

for d in infomap_v1_7_1 infomap_v2_0_0 infomap_v2_15_1; do
    echo "$d needs: $(objdump -T $d/Infomap | grep -o 'GLIBC_[0-9.]*' | sort -Vu | tail -1)"
done
