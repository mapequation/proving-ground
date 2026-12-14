#!/bin/bash
#
# Generates the synthetic LFR networks (generate_lfr.py) into
# Networks/infomap_input_v2/lfr/. Arguments after the script name are passed on.
#
#   Test (the 72 networks up to 3,000 nodes, a few minutes):
#     sbatch -J lfr-test -t 00:30:00 submit_lfr.sh --max-nodes 3000
#
#   All 180 (resumable: networks already there are skipped):
#     sbatch -J lfr submit_lfr.sh
#
# The first call downloads the LFR authors' C++ code (pinned commit, checksum
# checked) and compiles it with the GCC module, once.

#SBATCH -A hpc2n2026-113
#SBATCH -J lfr
#SBATCH --output=RES-%x-%j.out
#SBATCH --error=RES-%x-%j.err
#SBATCH --mail-user=bofa0005@ad.umu.se
#SBATCH --mail-type=FAIL
#SBATCH -C skylake              # Intel Skylake, like the benchmarks (no -p: only 'batch' is allowed)
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 1                   # the generator is single-threaded
#SBATCH --mem=16G              # the largest (100,000 nodes, 2M links) needs a few GB
#SBATCH -t 12:00:00

ml purge
ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3

cd $SLURM_SUBMIT_DIR
source /pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env/bin/activate

python -u generate_lfr.py "$@"
