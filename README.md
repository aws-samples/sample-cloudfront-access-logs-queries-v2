# CloudFront Access Logs Queries V2

This project modernizes the original [amazon-cloudfront-access-logs-queries sample](https://github.com/aws-samples/amazon-cloudfront-access-logs-queries/) by leveraging Amazon CloudFront's V2 Standard logging to deliver logs directly to Amazon S3 in a query-optimized format. Using Amazon Athena, you can analyze traffic patterns and user behavior across multiple distributions and time periods with efficient SQL queries.

## Architecture

![Architecture Diagram](architecture-diagram.drawio.png)

See [ARCHITECTURE.md](ARCHITECTURE.md) for detailed component descriptions.

The sample leverages CloudFront V2 Standard logging which exports logs directly in Apache Hive partitioned format to S3, eliminating the need for CSV conversion and providing native Parquet support for efficient querying.

## Key Improvements

- Uses CloudFront V2 Standard logging which exports logs directly in Apache Hive partitioned format
- Native Parquet file format support, eliminating CSV conversion overhead
- Automated partition management using AWS Lambda and EventBridge
- Infrastructure as Code using AWS CDK
- Observability built-in using AWS Lambda Powertools
- Support for multiple CloudFront distributions in a single aggregated view

## Prerequisites

- Python 3.13 or later
- AWS CDK v2 (2.178.2 or later)
- AWS CLI configured with appropriate credentials
- Node.js 22.x or later (for CDK)
- An AWS account with permissions to create:
  - S3 buckets
  - CloudFront distributions
  - Lambda functions
  - Glue databases and tables
  - Athena workgroups
  - IAM roles and policies
  - VPC resources
  - EventBridge rules

## Supported AWS Regions

**Important**: This sample must be deployed to **us-east-1** only, as CloudFront access logs are delivered exclusively to this region.

The sample requires:
- AWS Lambda
- Amazon Athena
- AWS Glue
- Amazon CloudFront (global service)
- Amazon S3

For the latest Lambda Powertools layer availability, see the [Powertools documentation](https://docs.powertools.aws.dev/lambda/python/latest/#lambda-layer).

## Configuration Parameters

The stack supports the following optional parameters:

- **IATransitionDays** (default: 30): Number of days before transitioning logs to S3 Infrequent Access storage class
- **LogRetentionDays** (default: 90): Number of days to retain CloudFront logs before automatic deletion
- **AdditionalDistributionIds** (default: empty): Comma-separated list of additional CloudFront distribution IDs for multi-distribution logging
- **EnableVPCFlowLogs** (default: false): Enable VPC Flow Logs for network traffic analysis and troubleshooting
- **AthenaResultsRetentionDays** (default: 7): Number of days to retain Athena query results before automatic deletion

Example deployment with parameters:
```bash
cdk deploy \
  --parameters IATransitionDays=60 \
  --parameters LogRetentionDays=180 \
  --parameters EnableVPCFlowLogs=true \
  --parameters AdditionalDistributionIds="E987654321,E555666777"
```

## Project Setup

Clone the repository:
```bash
git clone https://github.com/aws-samples/sample-cloudfront-access-logs-queries-v2 cloudfront-access-logs-queries-v2
cd cloudfront-access-logs-queries-v2
```

Create and activate a Python virtual environment:
```bash
python -m venv .venv
source .venv/bin/activate  # On Windows use: .venv\Scripts\activate
```

Install dependencies:
```bash
pip install -r requirements.txt
```

## Deployment

Bootstrap CDK (if not already done in your account/region):
```bash
cdk bootstrap
```

Deploy the stack:
```bash
cdk deploy
```

This will create:
- S3 bucket for CloudFront logs with Hive-compatible partitioning
- Glue Database and Table with proper partition schema
- Athena Workgroup for query execution
- Lambda function for automated partition management
- EventBridge rule for hourly partition creation
- Required IAM roles and permissions
- CloudWatch dashboards and alarms for monitoring

### Required IAM Permissions

To deploy this sample, you must have permissions to create and manage the following resources:

**S3:**
- CRUD operations on S3 buckets
- Bucket policy and lifecycle configuration management

**CloudFront:**
- CRUD operations on CloudFront distributions
- Origin access control configuration

**Lambda:**
- CRUD operations on Lambda functions
- Function configuration and environment variables

**Glue:**
- CRUD operations on Glue databases and tables
- Partition management

**Athena:**
- CRUD operations on Athena workgroups
- Query execution permissions

**CloudWatch Logs:**
- CRUD operations on log groups
- Log delivery destination configuration

**VPC & Networking:**
- CRUD operations on VPCs, subnets, and security groups
- VPC endpoint creation and management

**IAM:**
- Create and manage service roles for Lambda, Glue, and CloudFront
- Attach and manage IAM policies
- Pass roles to AWS services

**CloudWatch & EventBridge:**
- Create and manage CloudWatch alarms and dashboards
- Create and manage EventBridge rules and targets

**SQS:**
- CRUD operations on SQS queues for dead letter queue functionality

**CDK Bootstrap (one-time per account/region):**
- Permissions to create CDK bootstrap stack (S3 bucket, ECR repository, IAM roles)

## CloudFront Configuration

**Note:** This sample creates a demo CloudFront distribution to demonstrate the logging infrastructure. For production use, you would configure your existing CloudFront distributions to use the logging bucket created by this stack.

After deployment, you can configure additional CloudFront distribution(s):

### Single Distribution Setup
1. Configure your CloudFront distribution to use V2 Standard logging
2. Set the S3 bucket created by this stack as the logging destination
3. Enable Parquet format for logs
4. Set the log prefix to: `AWSLogs/aws-account-id={account-id}/CloudFront/DistributionId={distribution-id}/`

### Multiple Distributions Setup
To aggregate logs from multiple CloudFront distributions:

#### Step 1: Initial Single Distribution Deployment
Deploy the stack first with a single distribution to create the infrastructure:

```bash
# Initial deployment creates S3 bucket and infrastructure
cdk deploy
```

This creates the logging bucket and all required AWS resources.

#### Step 2: Add Additional Distributions
Update the deployment with additional distribution IDs:

```bash
# Add additional distributions via parameters
cdk deploy --parameters AdditionalDistributionIds="E987654321,E555666777"
```

#### Step 3: Configure Each Distribution
For each distribution (including the primary), configure CloudFront logging:

**Primary Distribution (created by CDK):**
- Already configured automatically by the stack

**Additional Distributions:**
1. Navigate to CloudFront console
2. Edit each additional distribution
3. Configure logging settings:
   - **Standard logging**: Enabled
   - **S3 bucket**: Use the bucket created by this stack
   - **Log format**: Parquet
   - **Log prefix**: `AWSLogs/aws-account-id={account-id}/CloudFront/DistributionId={distribution-id}/`

#### Partition Structure
The system automatically creates partitions for all distributions:
```
s3://bucket/AWSLogs/aws-account-id=123456789012/CloudFront/DistributionId=E123456789/year=2025/month=09/day=19/hour=10/
s3://bucket/AWSLogs/aws-account-id=123456789012/CloudFront/DistributionId=E987654321/year=2025/month=09/day=19/hour=10/
```

## Querying Logs

The Glue table is automatically partitioned by `distribution_id/year/month/day/hour`, optimized for efficient querying of specific distributions.

### Using the Formatted View (Recommended)

The `formatted_logs` view provides cleaned data types and a proper timestamp field for easy querying:

#### Time-Based Queries Across All Distributions
```sql
-- Recent requests from all distributions (last hour with partition pruning)
SELECT distribution_id, request_ip, uri, status, bytes
FROM "cloudfront_logs_db"."formatted_logs"
WHERE year = '2025'
  AND month = '09'
  AND day = '19'
  AND hour = '15'
  AND timestamp > current_timestamp - interval '1' hour
ORDER BY timestamp DESC;

-- Traffic analysis across all distributions today (with partition pruning)
SELECT 
    distribution_id,
    COUNT(*) as requests,
    SUM(bytes) as total_bytes,
    COUNT(DISTINCT request_ip) as unique_ips
FROM "cloudfront_logs_db"."formatted_logs"
WHERE year = '2025'
  AND month = '09'
  AND day = '19'
  AND date(timestamp) = current_date
GROUP BY distribution_id
ORDER BY requests DESC;
```

#### Specific Distribution Queries
```sql
-- Query specific distribution for time range (with partition pruning)
SELECT request_ip, uri, status, bytes, timestamp
FROM "cloudfront_logs_db"."formatted_logs"
WHERE distribution_id = 'E123456789'
  AND year = '2025'
  AND month = '09'
  AND day = '19'
  AND hour IN ('10', '11')
  AND timestamp BETWEEN timestamp '2025-09-19 10:00:00' 
                    AND timestamp '2025-09-19 11:00:00'
ORDER BY timestamp DESC;

-- Top URIs for specific distribution (today with partition pruning)
SELECT uri, COUNT(*) as requests, SUM(bytes) as total_bytes
FROM "cloudfront_logs_db"."formatted_logs"
WHERE distribution_id = 'E123456789'
  AND year = '2025'
  AND month = '09'
  AND day = '19'
  AND date(timestamp) = current_date
GROUP BY uri
ORDER BY requests DESC
LIMIT 10;
```

#### Subset of Distributions
```sql
-- Query subset of distributions (with partition pruning for last 24 hours)
SELECT 
    distribution_id,
    uri,
    COUNT(*) as requests,
    AVG(time_taken) as avg_response_time
FROM "cloudfront_logs_db"."formatted_logs"
WHERE distribution_id IN ('E123456789', 'E987654321')
  AND year = '2025'
  AND month = '09'
  AND day IN ('18', '19')
  AND timestamp > current_timestamp - interval '24' hour
GROUP BY distribution_id, uri
ORDER BY requests DESC;

-- Error analysis across specific distributions (with partition pruning)
SELECT 
    distribution_id,
    status,
    COUNT(*) as error_count,
    COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (PARTITION BY distribution_id) as error_percentage
FROM "cloudfront_logs_db"."formatted_logs"
WHERE distribution_id IN ('E123456789', 'E987654321')
  AND year = '2025'
  AND month = '09'
  AND day = '19'
  AND status >= 400
  AND date(timestamp) = current_date
GROUP BY distribution_id, status
ORDER BY distribution_id, error_count DESC;
```

#### Advanced Analytics Queries
```sql
-- Geographic analysis using edge locations (with partition pruning)
SELECT 
    location,
    distribution_id,
    COUNT(*) as requests,
    AVG(time_taken) as avg_response_time,
    SUM(bytes) as total_bytes
FROM "cloudfront_logs_db"."formatted_logs"
WHERE year = '2025'
  AND month = '09'
  AND day = '19'
  AND hour = '15'
  AND timestamp > current_timestamp - interval '1' hour
GROUP BY location, distribution_id
ORDER BY requests DESC;

-- Cache performance analysis (with partition pruning)
SELECT 
    distribution_id,
    result_type,
    COUNT(*) as requests,
    COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (PARTITION BY distribution_id) as percentage
FROM "cloudfront_logs_db"."formatted_logs"
WHERE year = '2025'
  AND month = '09'
  AND day = '19'
  AND date(timestamp) = current_date
GROUP BY distribution_id, result_type
ORDER BY distribution_id, requests DESC;

-- User agent analysis (with partition pruning for last 24 hours)
SELECT 
    distribution_id,
    CASE 
        WHEN user_agent LIKE '%Mobile%' THEN 'Mobile'
        WHEN user_agent LIKE '%Bot%' OR user_agent LIKE '%bot%' THEN 'Bot'
        ELSE 'Desktop'
    END as device_type,
    COUNT(*) as requests,
    SUM(bytes) as total_bytes
FROM "cloudfront_logs_db"."formatted_logs"
WHERE year = '2025'
  AND month = '09'
  AND day IN ('18', '19')
  AND timestamp > current_timestamp - interval '24' hour
GROUP BY 
    distribution_id, 
    CASE 
        WHEN user_agent LIKE '%Mobile%' THEN 'Mobile'
        WHEN user_agent LIKE '%Bot%' OR user_agent LIKE '%bot%' THEN 'Bot'
        ELSE 'Desktop'
    END
ORDER BY distribution_id, requests DESC;
```

### Partition Pruning for Performance

For optimal query performance and cost efficiency, **always include partition filters** in your WHERE clause. Athena charges based on data scanned, so partition pruning can significantly reduce costs.

#### Best Practices

**✅ Always include partition columns in WHERE clause:**
```sql
-- Efficient: Uses all partition columns
SELECT *
FROM "cloudfront_logs_db"."formatted_logs"
WHERE year = '2025'
  AND month = '09'
  AND day = '19'
  AND hour = '10'
  AND distribution_id = 'E123456789';
```

**✅ Use partition columns for time ranges:**
```sql
-- Efficient: Partition filters + timestamp filter
SELECT *
FROM "cloudfront_logs_db"."formatted_logs"
WHERE year = '2025'
  AND month = '09'
  AND day IN ('18', '19')           -- Multiple days
  AND hour IN ('10', '11', '12')    -- Multiple hours
  AND timestamp BETWEEN timestamp '2025-09-19 10:00:00' 
                    AND timestamp '2025-09-19 12:59:59'
  AND distribution_id IN ('E123456789', 'E987654321');
```

**❌ Avoid queries without partition filters:**
```sql
-- Inefficient: Scans ALL partitions (expensive!)
SELECT *
FROM "cloudfront_logs_db"."formatted_logs"
WHERE timestamp > timestamp '2025-09-19 10:00:00';

-- Inefficient: No time-based partition filters
SELECT *
FROM "cloudfront_logs_db"."formatted_logs"
WHERE request_ip = '192.168.1.1';
```

#### Partition Column Reference

The table is partitioned by these columns in order (use them in WHERE clauses):
1. `distribution_id` (string): 'E123456789' - **Primary partition for optimal single-distribution queries**
2. `year` (string): '2025'
3. `month` (string): '09' 
4. `day` (string): '19'
5. `hour` (string): '10'

#### Performance Tips

1. **Filter by distribution_id first** when querying specific distributions for maximum efficiency
2. **Always include time partitions** when querying time ranges
2. **Use IN clauses** for multiple values: `day IN ('18', '19')`
3. **Combine partition filters** with timestamp filters for precision
4. **Filter by distribution_id** when querying specific distributions
5. **Use LIMIT** to reduce data transfer costs
6. **Avoid SELECT *** - specify only needed columns

## Development

To continue development:

Activate the virtual environment:
```bash
source .venv/bin/activate  # On Windows use: .venv\Scripts\activate
```

Make changes to the CDK stack in `cf_access_logs_queries_v2/cf_access_logs_queries_v2_stack.py`

Update Lambda function code in the functions directory

Deploy changes:
```bash
cdk diff    # Review changes
cdk deploy  # Deploy changes
```

## Testing

Run the test suite:
```bash
# Install test dependencies
pip install -r requirements-dev.txt

# Run all tests
python -m pytest tests/ -v

# Run with coverage
python -m pytest tests/ --cov=functions --cov-report=html
```

## Security Scanning

This project includes automated security scanning:

**CDK Nag**: Enabled in `app.py` via `AwsSolutionsChecks` aspect
- Runs security and compliance checks during `cdk synth`
- Validates IAM policies, encryption, and AWS best practices

**Bandit**: Python security linter
- Configuration in `.bandit` file
- Excludes test directories from hardcoded credential checks

**Semgrep**: Static analysis for security patterns
- Suppression comments used for intentional patterns (e.g., polling sleep)
- Configuration in `.semgrepignore`

To run security checks locally:
```bash
# Install security tools
pip install bandit semgrep

# Run bandit
bandit -r functions/ cf_access_logs_queries_v2/

# Run semgrep
semgrep --config=auto .
```

## Project Structure
```
cloudfront-access-logs-queries-v2/
├── README.md
├── app.py                     # CDK app entry point
├── cf_access_logs_queries_v2/
│   └── cf_access_logs_queries_v2_stack.py  # Main CDK stack
├── functions/
│   ├── register_partition.py  # Partition management Lambda
│   └── create_view.py         # View creation Lambda
├── tests/
│   ├── unit/                  # Unit tests
│   └── integration/           # Integration tests
├── requirements.txt           # Python dependencies
├── requirements-dev.txt       # Development dependencies
├── cdk.json                  # CDK configuration
└── architecture-diagram.drawio # Architecture diagram
```

## Monitoring and Observability

The sample includes built-in monitoring:

- **CloudWatch Metrics**: Partition creation success/failure rates
- **CloudWatch Alarms**: Lambda errors, duration, and DLQ messages
- **CloudWatch Dashboard**: Comprehensive monitoring view
- **Lambda Powertools**: Structured logging, tracing, and metrics
- **VPC Flow Logs** (optional): Network traffic analysis for Lambda VPC connectivity troubleshooting. Enable via `EnableVPCFlowLogs=true` parameter.

## Troubleshooting

### Partition Creation Failures

**Symptom**: Lambda function errors or partitions not appearing in Athena

**Solutions**:
1. Check CloudWatch Logs for the partition manager Lambda
2. Verify distribution IDs are valid (E followed by 13 alphanumeric characters)
3. Ensure S3 bucket has logs in the expected Hive partition structure
4. Check IAM permissions for Lambda to access Glue and Athena
5. Review Dead Letter Queue for failed invocations

### Query Performance Issues

**Symptom**: Athena queries are slow or expensive

**Solutions**:
1. Always include partition filters in WHERE clause (`year`, `month`, `day`, `hour`, `distribution_id`)
2. Use the `formatted_logs` view instead of raw table
3. Limit time ranges to necessary periods
4. Use `LIMIT` clause for exploratory queries
5. Select only needed columns instead of `SELECT *`

### No Logs Appearing

**Symptom**: CloudFront logs not arriving in S3

**Solutions**:
1. Verify CloudFront distribution logging is enabled
2. Check logging bucket and prefix configuration
3. Ensure Parquet format is selected
4. Wait up to 15 minutes for first logs to appear
5. Verify bucket policy allows `delivery.logs.amazonaws.com` to write

### CDK Deployment Failures

**Symptom**: `cdk deploy` fails

**Solutions**:
1. Run `cdk bootstrap` if not done previously
2. Check AWS credentials are configured: `aws sts get-caller-identity`
3. Verify IAM permissions for deployment
4. Check for resource limits (VPCs, S3 buckets) in your account
5. Review CloudFormation stack events in AWS Console

### View Creation Errors

**Symptom**: Custom resource for view creation fails

**Solutions**:
1. Check Lambda logs for the CreateViewLambda function
2. Verify Glue database and table exist
3. Ensure Athena workgroup is accessible
4. Check SQL syntax in view definition

### VPC Connectivity Issues

**Symptom**: Lambda functions timing out or unable to reach AWS services

**Solutions**:
1. Enable VPC Flow Logs by redeploying with `--parameters EnableVPCFlowLogs=true`
2. Check VPC Flow Logs in S3 to analyze network traffic patterns
3. Verify VPC endpoints (S3, Glue, Athena) are properly configured
4. Ensure security group allows outbound HTTPS (port 443) to VPC CIDR
5. Check Lambda execution role has necessary permissions

## Cleanup

To remove all resources:
```bash
cdk destroy
```

## Security

See [CONTRIBUTING](CONTRIBUTING.md#security-issue-notifications) for more information.

Key security features:
- VPC isolation with no internet access for Lambda functions
- S3 encryption at rest and SSL enforcement
- IAM roles with least privilege permissions
- CloudWatch monitoring and alerting
- Input validation to prevent injection attacks

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for contribution guidelines.

## License

This project is licensed under the MIT-0 License - see the [LICENSE](LICENSE) file for details.

## CDK-Nag Suppressions

The following cdk-nag findings are suppressed with documented reasoning:

### S3 Buckets
- **AwsSolutions-S1**: LoggingBucket *(logging bucket is the log destination itself; adding access logging adds cost without benefit for a sample)*
- **AwsSolutions-S1**: MainBucket *(unnecessary for demo website bucket)*

### CloudFront Distribution
- **AwsSolutions-CFR1**: Geo restrictions *(unnecessary for demo distribution)*
- **AwsSolutions-CFR2**: AWS WAF integration *(unnecessary for demo distribution)*
- **AwsSolutions-CFR3**: Access logging *(handled via V2 Standard logging to S3, not legacy CloudFront access logs)*
- **AwsSolutions-CFR4**: TLS minimum version *(demo uses default CloudFront viewer certificate which does not support custom TLS minimum)*

### IAM - CDK-Managed Resources
- **AwsSolutions-IAM4**: CDKBucketDeployment `AWSLambdaBasicExecutionRole` *(CDK-managed construct, custom policy not feasible)*
- **AwsSolutions-IAM5**: CDKBucketDeployment S3 action and resource wildcards *(CDK-managed construct, not user-configurable)*

### IAM - Wildcard Permissions
- **AwsSolutions-IAM5**: GlueAccessRole Glue table wildcard *(read-only access to all tables including partitions)*
- **AwsSolutions-IAM5**: RegisterPartitionLambda S3 wildcards *(generated by CDK grant_read_write() helper)*
- **AwsSolutions-IAM5**: CreateViewLambda S3 and Glue wildcards *(S3 for Athena results, Glue because views are stored as tables)*

### VPC Endpoints
- **CdkNagValidationFailure** (AwsSolutions-EC23): GlueEndpoint/AthenaEndpoint SecurityGroup *(VPC CIDR block is resolved at deployment time via CloudFormation Fn::GetAtt intrinsic function, not during CDK synthesis. CDK Nag cannot validate the actual CIDR value. Security groups correctly restrict ingress to VPC CIDR only.)*
