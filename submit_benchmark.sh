#!/bin/bash

# Project account
#SBATCH -A hpc2n2026-113

# Job name
#SBATCH -J InfomapBenchmark

# Output and error logging (%j -> SLURM Job ID)
#SBATCH --output=RES-%j.out
#SBATCH --error=RES-%j.err

# Email notification
#SBATCH --mail-user=bofa0005@ad.umu.se
#SBATCH --mail-type=FAIL
#SBATCH --mail-type=REQUEUE

# ---------------------------------------------------------------------
# RESOURCE ALLOCATION (Choose one of the profiles below):
# ---------------------------------------------------------------------

# 1. TEST RUN (For fast tests on small datasets - DEFAULT):
#SBATCH -N 1
#SBATCH -n 1
#SBATCH -c 4                   # pl. 4 CPU mag
#SBATCH --mem=64G              # <<< ADJ HOZZÁ ENNYI MEMÓRIÁT (pl. 32 GB RAM)
#SBATCH -t 04:00:00            # Időkorlát (pl. 4 óra)

# 2. HARD RUN (For large datasets / high-memory nodes):
# Uncomment these lines and comment out TEST RUN above when running full benchmarks:
# #SBATCH -n 1
# #SBATCH -N 1
# #SBATCH -C largemem
# #SBATCH -c 60
# #SBATCH --time=24:00:00
# ---------------------------------------------------------------------

# Load required modules (matching the build environment)
ml purge
ml load GCC/12.3.0 OpenMPI/4.1.5 Python/3.11.3

# Change to the submission directory
cd $SLURM_SUBMIT_DIR

# Activate the Python virtual environment
source /pfs/proj/nobackup/fs/projnb10/icelab-complex-networks/bogi/env/bin/activate

# Set OpenMP thread count according to allocated CPU cores
export OMP_NUM_THREADS=$SLURM_CPUS_PER_TASK

# Run the benchmark execution script
# python run_benchmarks.py
python run_benchmarks_cluster.py --source netzschleuder --max-edges 1000 --output test.csv
