#!/bin/bash
#
# Usage: arguments after the script name are passed to run_benchmarks_cluster.py.
#
#   Test (short):
#     sbatch -J bench-test -t 00:20:00 submit_benchmark.sh --source netzschleuder --max-edges 1000 --output test.csv
#
#   Full run, one parallel job per source, each writing its own CSV:
#     for s in snap netzschleuder ogb pyg paths; do
#         sbatch -J bench-$s submit_benchmark.sh --source $s --output results_$s.csv
#     done
#
#   A job that hit its time limit: resubmit the same command, it resumes.
#
#   Merge when all jobs have finished:
#     head -1 results_snap.csv > benchmark_results3.csv
#     for f in results_*.csv; do tail -n +2 "$f" >> benchmark_results3.csv; done

# Project account
#SBATCH -A hpc2n2026-113

# Node type: always Intel Skylake (Xeon Gold 6132), like every benchmark so far, so
# runtimes and RAM stay comparable. No -p: HPC2N only accepts the default 'batch'
# partition and picks the real one (cpu_sky) from the -C feature.
#SBATCH -C skylake

# Job name
#SBATCH -J InfomapBenchmark

# Output and error logging (%x -> job name, %j -> SLURM Job ID)
#SBATCH --output=RES-%x-%j.out
#SBATCH --error=RES-%x-%j.err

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
#SBATCH -t 24:00:00            # Időkorlát (pl. 24 óra; ha kifut, újraküldve folytatja)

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
python run_benchmarks_cluster.py "$@"
