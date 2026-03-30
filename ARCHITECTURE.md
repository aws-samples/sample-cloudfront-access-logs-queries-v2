# Architecture Overview

## System Architecture Hierarchy

The sample follows this top-to-bottom architecture:

1. **User Layer**: End users accessing content
2. **Content Delivery**: CloudFront Distribution (serves content, generates logs)
3. **Storage Layer**: S3 buckets (website files + access logs)
4. **Data Catalog**: AWS Glue (database, table, partitions)
5. **Query Layer**: Amazon Athena (SQL queries on logs)
6. **Automation Layer**: Lambda + EventBridge (partition management)
7. **Monitoring Layer**: CloudWatch (metrics, logs, alarms)

## Data Flow

```
┌─────────────┐    ┌──────────────────┐    ┌─────────────────┐
│    User     │───▶│   CloudFront     │───▶│   S3 Bucket     │
│             │    │  Distribution    │    │ (Website Files) │
└─────────────┘    └──────────────────┘    └─────────────────┘
                            │
                            ▼
                   ┌─────────────────┐
                   │   S3 Bucket     │
                   │ (Access Logs)   │
                   │ Parquet Format  │
                   │ Hive Partitioned│
                   └─────────────────┘
                            │
                            ▼
                   ┌─────────────────┐    ┌─────────────────┐
                   │  Glue Database  │───▶│  Amazon Athena  │
                   │   & Table       │    │   Workgroup     │
                   └─────────────────┘    └─────────────────┘
                            ▲                       ▲
                            │                       │
                   ┌─────────────────┐              │
                   │ Lambda Function │              │
                   │ (Partition Mgr) │              │
                   └─────────────────┘              │
                            ▲                       │
                            │                       │
                   ┌─────────────────┐    ┌─────────────────┐
                   │   EventBridge   │    │  Data Analyst   │
                   │ (Hourly Timer)  │    │   (Queries)     │
                   └─────────────────┘    └─────────────────┘
```

## Components

### 1. CloudFront Distribution
- Serves content from S3 origin
- Generates access logs in V2 Standard format
- Exports logs directly to S3 in Parquet format with Hive partitioning

### 2. S3 Logging Bucket
- Stores CloudFront access logs
- Organized with Hive-compatible partitioning:
  ```
  s3://bucket/AWSLogs/aws-account-id={account}/CloudFront/DistributionId={dist-id}/year={yyyy}/month={mm}/day={dd}/hour={hh}/
  ```

### 3. AWS Glue
- **Database**: `cloudfront_logs_db`
- **Table**: `cloudfront_access_logs` with partition schema
- **View**: `formatted_logs` with cleaned data types and timestamp field

### 4. Amazon Athena
- Dedicated workgroup for log queries
- Queries data directly from S3 using Glue catalog
- Supports partition pruning for performance

### 5. Lambda Function (Partition Manager)
- Triggered hourly by EventBridge
- Creates new partitions for upcoming hour
- Cleans up old partitions based on retention policy
- Supports multiple CloudFront distributions

### 6. EventBridge
- Schedules Lambda function execution every hour
- Ensures partitions are ready before logs arrive

### 7. CloudWatch
- Monitors Lambda function performance
- Tracks partition creation metrics
- Provides dashboards and alarms

## Partition Structure

### S3 Path Hierarchy

CloudFront logs are stored in S3 with the following path structure:

```
s3://bucket/AWSLogs/
└── aws-account-id={account}/
    └── CloudFront/
        └── DistributionId={dist-id}/
            └── year={yyyy}/
                └── month={mm}/
                    └── day={dd}/
                        └── hour={hh}/
                            └── [parquet files]
```

### Glue Table Partition Hierarchy

The Glue table partitions data for query optimization in this order:

```
year=2025/
├── month=09/
│   ├── day=18/
│   │   ├── hour=10/
│   │   │   ├── distribution_id=E123456789/
│   │   │   └── distribution_id=E987654321/
│   │   └── hour=11/
│   │       ├── distribution_id=E123456789/
│   │       └── distribution_id=E987654321/
│   └── day=19/
│       └── hour=10/
│           ├── distribution_id=E123456789/
│           └── distribution_id=E987654321/
```

**Note:** The partition hierarchy (year → month → day → hour → distribution_id) is optimized for time-based queries. This differs from the S3 path structure where distribution_id appears earlier in the path.

This structure enables efficient querying by:
- Time ranges (year/month/day/hour)
- Specific distributions
- Subsets of distributions
- Cross-distribution analytics

## Query Performance

### Efficient Queries (with partition pruning)
```sql
-- Good: Uses partition columns
WHERE year='2025' AND month='09' AND distribution_id='E123456789'

-- Good: Uses timestamp with specific distribution
WHERE timestamp > '2025-09-19 10:00:00' AND distribution_id='E123456789'
```

### Less Efficient Queries
```sql
-- Scans all partitions
WHERE timestamp > '2025-09-19 10:00:00'

-- No partition filtering
WHERE request_ip = '192.168.1.1'
```

## Multi-Distribution Support

The architecture supports aggregating logs from multiple CloudFront distributions:

1. **Deployment**: Specify additional distribution IDs as CDK parameters
2. **Configuration**: Configure each distribution with the same S3 bucket
3. **Partitioning**: Lambda creates partitions for all distributions
4. **Querying**: Use `distribution_id` column to filter or aggregate across distributions
