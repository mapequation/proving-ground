#!/bin/bash
#
# Step 2: structural properties of every converted network (compute_features.py).
# Arguments after the script name are passed to compute_features.py.
#
#   Test (a few networks, minutes):
#     sbatch -J feat-test -t 00:15:00 submit_features.sh --limit 20 --output features_test.csv
#
#   Full run (one job; resumable -- resubmit the same line if it hits the time limit):
#     sbatch -J features submit_features.sh --output network_features.csv
#
#   Fill newer columns (dangling nodes, degree std, leaf/twin share, mixing time,
#   Hashimoto radius, degree entropy / Gini / skewness) into an existing CSV;
#   only empty cells are computed, other values kept:
#     sbatch -J feat-add -t 06:00:00 submit_features.sh --add-columns --output network_features.csv
#
# Only reads Networks/infomap_input (networks the benchmark already converted),
# so it can run at the same time as the benchmark jobs.

#SBATCH -A hpc2n2026-113
#SBATCH -J features
#SBATCH --output=RES-%x-%j.out
#SBATCH --error=RES-%x-%j.err
#SBATCH --mail-user=bofa0005@ad.umu.se
#SBATCH --mail-type=FAIL
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 1                   # igraph runs these measures on one core
#SBATCH --mem=16G              # the largest networks (5M edges) need a few GB
#SBATCH -t 06:00:00            # most networks take seconds; the largest a few minutes

ml purge
ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3

cd $SLURM_SUBMIT_DIR
source /pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env/bin/activate

python compute_features.py "$@"
